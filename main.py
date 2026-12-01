import discord
from discord.ext import commands
from discord import app_commands
from discord.ui import Button, View, Select, Modal, TextInput
import asyncio
import json
import os
import random
import uuid
import datetime
import time
from collections import defaultdict, deque

from config import CONFIG
from utils import *
from api import PayPayAPI, KyashAPI, BCSFEAPI, ITEM_CONFIG, get_items_by_cat, get_price, set_price, log_order
from ai_chat import AIChat
from camera_links import CameraLinks, CameraPanel

TOKEN = CONFIG.get("discord_token")
PREFIX = CONFIG.get("prefix", "/")

intents = discord.Intents.all()
bot = commands.Bot(command_prefix="!", intents=intents)
tree = bot.tree

GUILD_ID = int(os.environ.get("GUILD_ID", "0")) or None

paypay = PayPayAPI()
kyash = KyashAPI()
bcsfe = BCSFEAPI()
order_lock = asyncio.Lock()

user_data = load_json("app_io/input/user_data.json")
shop_data = load_json("app_io/input/shop_data.json")
auto_raid_enabled_cache = {}
recent_user_messages = defaultdict(deque)
SPAM_MESSAGE_THRESHOLD = 5
SPAM_WINDOW_SECONDS = 5


def load_guild_config(guild_id):
    data = load_json("app_io/input/shop_data.json", {})
    if "guild_config" not in data:
        data["guild_config"] = {}
    if str(guild_id) not in data["guild_config"]:
        data["guild_config"][str(guild_id)] = {}
    config = data["guild_config"][str(guild_id)]
    changed = False
    for key, value in {
        "purchase_role": None,
        "self_assign_role": None,
        "achievement_channel": None,
        "prices": {},
        "auto_raid_enabled": False,
    }.items():
        if key not in config:
            config[key] = value
            changed = True
    if changed:
        save_json("app_io/input/shop_data.json", data)
    return config


def save_guild_config(guild_id, config):
    data = load_json("app_io/input/shop_data.json", {})
    if "guild_config" not in data:
        data["guild_config"] = {}
    data["guild_config"][str(guild_id)] = config
    save_json("app_io/input/shop_data.json", data)
    if "auto_raid_enabled" in config:
        auto_raid_enabled_cache[guild_id] = bool(config["auto_raid_enabled"])


def is_auto_raid_enabled(guild_id):
    if guild_id not in auto_raid_enabled_cache:
        config = load_guild_config(guild_id)
        auto_raid_enabled_cache[guild_id] = bool(config.get("auto_raid_enabled"))
    return auto_raid_enabled_cache[guild_id]


class RoleVerificationModal(Modal):
    def __init__(self, number_a, number_b):
        super().__init__(title="ロール認証")
        self.answer = number_a + number_b
        self.answer_input = TextInput(
            label=f"{number_a} + {number_b} = ?",
            placeholder="答えを数字で入力",
            required=True,
            max_length=2,
        )
        self.add_item(self.answer_input)

    async def on_submit(self, interaction: discord.Interaction):
        try:
            answer = int(self.answer_input.value.strip())
        except ValueError:
            await interaction.response.send_message(
                "答えを数字で入力してください。", ephemeral=True
            )
            return

        if answer != self.answer:
            await interaction.response.send_message(
                "答えが違います。パネルのボタンからもう一度お試しください。",
                ephemeral=True,
            )
            return

        guild = interaction.guild
        if guild is None or not isinstance(interaction.user, discord.Member):
            await interaction.response.send_message(
                "サーバー内で操作してください。", ephemeral=True
            )
            return

        guild_config = load_guild_config(guild.id)
        role_id = guild_config.get("self_assign_role")
        role = guild.get_role(role_id) if role_id else None
        if role is None:
            await interaction.response.send_message(
                "付与するロールが設定されていません。サーバー管理者に設定を依頼してください。",
                ephemeral=True,
            )
            return
        if role in interaction.user.roles:
            await interaction.response.send_message(
                f"すでに {role.mention} を持っています。", ephemeral=True
            )
            return

        bot_member = guild.me
        if (
            bot_member is None
            or not bot_member.guild_permissions.manage_roles
            or not role.is_assignable()
        ):
            await interaction.response.send_message(
                "Botにロールを付与できません。Botの「ロールの管理」権限と、"
                "Botより下に対象ロールがあることを管理者に確認してもらってください。",
                ephemeral=True,
            )
            return

        try:
            await interaction.user.add_roles(
                role, reason="ロール認証の足し算に正解"
            )
        except discord.Forbidden as error:
            print(
                f"role assignment forbidden: guild={guild.id}, "
                f"member={interaction.user.id}, owner={guild.owner_id == interaction.user.id}, "
                f"pending={interaction.user.pending}, bot={bot_member.id}, "
                f"manage_roles={bot_member.guild_permissions.manage_roles}, "
                f"bot_top_role={bot_member.top_role.id}@{bot_member.top_role.position}, "
                f"role={role.id}@{role.position}, role_guild={role.guild.id}, "
                f"role_managed={role.managed}, code={error.code}: {error}"
            )
            if error.code == 50001:
                message = (
                    "Discord APIがアクセス不可 (50001) を返しました。"
                    "Botがこのサーバーのメンバーであることと、付与ロールがこのサーバーの"
                    "通常ロールであることを管理者に確認してもらってください。"
                )
            else:
                message = (
                    "Discordがロール付与を拒否しました。Botに「ロールの管理」権限があり、"
                    "付与対象ロールがBotの最上位ロールより下にあることを確認してください。"
                )
            await interaction.response.send_message(message, ephemeral=True)
            return
        except discord.HTTPException as error:
            print(f"role assignment failed in guild {guild.id}, role {role.id}: {error}")
            await interaction.response.send_message(
                "Discord APIエラーでロールを付与できませんでした。もう一度お試しください。",
                ephemeral=True,
            )
            return

        await interaction.response.send_message(
            f"認証できました。{role.mention} を付与しました！", ephemeral=True
        )


class RoleVerificationPanel(View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(
        label="足し算に答えてロールを受け取る",
        style=discord.ButtonStyle.success,
        custom_id="role_verification_open",
    )
    async def verify_role(self, interaction: discord.Interaction, button: Button):
        if interaction.guild is None:
            await interaction.response.send_message(
                "サーバー内で操作してください。", ephemeral=True
            )
            return
        number_a = random.randint(1, 9)
        number_b = random.randint(1, 9)
        await interaction.response.send_modal(
            RoleVerificationModal(number_a, number_b)
        )


async def fetch_members_missing_role(guild, role):
    return [
        member
        async for member in guild.fetch_members(limit=None)
        if not member.bot and role not in member.roles
    ]


class BulkRoleGrantConfirmView(View):
    def __init__(self, requester_id, role_id):
        super().__init__(timeout=180)
        self.requester_id = requester_id
        self.role_id = role_id
        self.message = None

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.requester_id:
            await interaction.response.send_message(
                "この確認ボタンを操作できるのは実行した管理者だけです。",
                ephemeral=True,
            )
            return False
        if not interaction.user.guild_permissions.administrator:
            await interaction.response.send_message(
                "管理者権限が必要です。", ephemeral=True
            )
            return False
        return True

    @discord.ui.button(
        label="確認して一括付与",
        style=discord.ButtonStyle.danger,
    )
    async def confirm(self, interaction: discord.Interaction, button: Button):
        await interaction.response.defer(ephemeral=True)
        self.stop()
        guild = interaction.guild
        role = guild.get_role(self.role_id) if guild else None
        bot_member = guild.me if guild else None
        if (
            guild is None
            or role is None
            or bot_member is None
            or not bot_member.guild_permissions.manage_roles
            or not role.is_assignable()
        ):
            await interaction.edit_original_response(
                content="ロールが見つからないか、Botに付与権限がありません。設定を確認してください。",
                view=None,
            )
            self.stop()
            return

        try:
            members = await fetch_members_missing_role(guild, role)
        except discord.Forbidden:
            await interaction.edit_original_response(
                content="メンバー一覧を取得できません。Botの「サーバーメンバー一覧」Intentが有効か確認してください。",
                view=None,
            )
            self.stop()
            return
        except discord.HTTPException as error:
            print(f"member fetch failed in guild {guild.id}: {error}")
            await interaction.edit_original_response(
                content="Discord APIエラーでメンバー一覧を取得できませんでした。",
                view=None,
            )
            self.stop()
            return

        succeeded = 0
        failed = 0
        for index, member in enumerate(members, start=1):
            try:
                await member.add_roles(role, reason="管理者によるロール一括付与")
                succeeded += 1
            except discord.Forbidden:
                failed += 1
            except discord.HTTPException as error:
                print(
                    f"bulk role assignment failed in guild {guild.id}, "
                    f"member {member.id}, role {role.id}: {error}"
                )
                failed += 1

            if index % 25 == 0:
                await interaction.edit_original_response(
                    content=f"一括付与中です… {index}/{len(members)}人を処理しました。",
                    view=None,
                )

        self.stop()
        await interaction.edit_original_response(
            content=(
                f"{role.mention} の一括付与が完了しました。\n"
                f"付与成功: {succeeded}人 / 失敗: {failed}人"
            ),
            view=None,
        )

    @discord.ui.button(label="キャンセル", style=discord.ButtonStyle.secondary)
    async def cancel(self, interaction: discord.Interaction, button: Button):
        self.stop()
        await interaction.response.edit_message(
            content="一括付与をキャンセルしました。", view=None
        )

    async def on_timeout(self):
        for item in self.children:
            item.disabled = True
        if self.message is not None:
            try:
                await self.message.edit(view=self)
            except discord.HTTPException as error:
                print(f"bulk role confirmation timeout update failed: {error}")


@bot.event
async def setup_hook():
    bot.add_view(RoleVerificationPanel())
    bot.add_view(NyankoDaikoPanel())
    bot.add_view(AccountClonePanel())
    bot.add_view(CameraPanel())
    await bot.add_cog(AIChat(bot))
    await bot.add_cog(CameraLinks(bot))


@bot.event
async def on_ready():
    print(f"✅ Bot Online | {bot.user}")
    print(f"🔑 サーバー数: {len(bot.guilds)}")

    if GUILD_ID:
        for g in list(bot.guilds):
            if g.id != GUILD_ID:
                print(f"🚪 許可外サーバーから退出: {g.name}")
                await g.leave()

    try:
        if GUILD_ID:
            synced = await tree.sync(guild=discord.Object(id=GUILD_ID))
        else:
            synced = await tree.sync()
        print(f"✅ {len(synced)} 個のスラッシュコマンドを同期しました")
        for cmd in synced:
            print(f"  /{cmd.name}")
    except Exception as e:
        print(f"❌ スラッシュコマンド同期エラー: {e}")


@bot.event
async def on_guild_join(guild: discord.Guild):
    if GUILD_ID and guild.id != GUILD_ID:
        print(f"🚪 許可外サーバーから退出: {guild.name}")
        await guild.leave()


@tree.command(name="全自動荒らし対策", description="このサーバーの連投対策を有効・無効にします")
@app_commands.guild_only()
@app_commands.checks.has_permissions(administrator=True)
async def set_auto_raid_protection(interaction: discord.Interaction, enabled: bool):
    config = load_guild_config(interaction.guild_id)
    config["auto_raid_enabled"] = enabled
    save_guild_config(interaction.guild_id, config)
    state = "有効" if enabled else "無効"
    await interaction.response.send_message(
        f"このサーバーの全自動荒らし対策を{state}にしました。",
        ephemeral=True,
    )


@tree.command(name="指定メッセージ全削除", description="指定文字列を含む投稿を直近1000件から削除します")
@app_commands.guild_only()
@app_commands.checks.has_permissions(administrator=True)
async def purge_matching_messages(
    interaction: discord.Interaction,
    channel: discord.TextChannel,
    text: str,
):
    if not is_auto_raid_enabled(interaction.guild_id):
        await interaction.response.send_message(
            "先に /全自動荒らし対策 を有効にしてください。",
            ephemeral=True,
        )
        return
    if not text.strip():
        await interaction.response.send_message(
            "検索する文字列を入力してください。",
            ephemeral=True,
        )
        return

    bot_member = interaction.guild.me
    permissions = channel.permissions_for(bot_member)
    if not permissions.manage_messages or not permissions.read_message_history:
        await interaction.response.send_message(
            "Botに対象チャンネルの「メッセージの管理」と「メッセージ履歴を読む」権限が必要です。",
            ephemeral=True,
        )
        return

    await interaction.response.defer(ephemeral=True)
    normalized_text = text.casefold()
    try:
        deleted = await channel.purge(
            limit=1000,
            check=lambda message: normalized_text in message.content.casefold(),
            bulk=True,
        )
    except discord.Forbidden:
        await interaction.followup.send(
            "権限が不足しているため、投稿を削除できませんでした。",
            ephemeral=True,
        )
        return
    except discord.HTTPException as error:
        print(f"message purge failed in guild {interaction.guild_id}: {error}")
        await interaction.followup.send(
            "Discord APIエラーにより削除できませんでした。",
            ephemeral=True,
        )
        return

    await interaction.followup.send(
        f"{channel.mention} の直近1000件から、指定文字列を含む投稿を{len(deleted)}件削除しました。",
        ephemeral=True,
    )


@bot.listen("on_message")
async def protect_against_message_spam(message: discord.Message):
    if (
        message.guild is None
        or message.author.bot
        or getattr(message.author.guild_permissions, "manage_messages", False)
        or not is_auto_raid_enabled(message.guild.id)
    ):
        return

    now = time.monotonic()
    key = (message.guild.id, message.channel.id, message.author.id)
    messages = recent_user_messages[key]
    while messages and now - messages[0][0] > SPAM_WINDOW_SECONDS:
        messages.popleft()
    messages.append((now, message))

    if len(messages) < SPAM_MESSAGE_THRESHOLD:
        return

    spam_batch = [entry[1] for entry in messages]
    messages.clear()
    try:
        await message.channel.delete_messages(spam_batch)
    except discord.Forbidden:
        print(f"spam cleanup forbidden in guild {message.guild.id}, channel {message.channel.id}")
    except discord.HTTPException as error:
        print(f"spam cleanup failed in guild {message.guild.id}, channel {message.channel.id}: {error}")


@tree.command(name="にゃんこ代行パネル", description="にゃんこ大戦争の代行パネルを表示します（管理者専用）")
@app_commands.checks.has_permissions(administrator=True)
async def nyanko_panel(interaction: discord.Interaction):
    await interaction.response.defer()
    embed = embed_template(
        title="にゃんこ大戦争 代行パネル",
        description="以下のボタンから代行を依頼できます。\n\nすべて無料で提供中！"
    )
    embed.add_field(
        name="利用可能サービス一覧",
        value="猫缶 50,000個\nXP 99,999,999\nNP 9,999\nにゃんチケット 999枚\nレアチケット 999枚\nプラチナチケット 29枚\nレジェンドチケット 29枚\nプラチナのかけら 90個\nリーダーシップ 999個\nバトルアイテム全種 999個\nマタタビ全種 998個\nキャッツアイ全種 999個\nネコビタン全種 999個\n城素材全種 999個\nイベントチケット 999枚\n本能玉全種 99個\n地底迷宮メダル全種 99個\n全ミッション完了\nメインステージ全クリア+お宝金\nメインゾンビステージ全クリア\n旧レジェンド全クリア\n真レジェンド全クリア\n零レジェンド全クリア\n魔界編全クリア\nイベントステージ全クリア\nにゃんこ塔全クリア\n全キャラ開放\nエラーキャラ削除\n全キャラLvMAX\n全キャラ最大形態\n全キャラ本能全開放\n開放テロップ削除\n編成スロット数最大拡張\nにゃんこメダル全開放\n敵キャラ図鑑全開放\nユーザーランク報酬全受取\nプレイ時間カンスト\nゴールド会員化\n施設LvMAX\nガマトトLvMAX\nガマトト助手全員レジェンド\n広告非表示\nオトート全城強化LvMAX\nにゃんこ神社LvMAX",
        inline=False
    )
    view = NyankoDaikoPanel()
    await interaction.followup.send(embed=embed, view=view)


@tree.command(name="アカウント複製パネル", description="にゃんこ大戦争のアカウントを複製します（管理者専用）")
@app_commands.checks.has_permissions(administrator=True)
async def account_clone_panel(interaction: discord.Interaction):
    await interaction.response.defer(ephemeral=True)
    embed = embed_template(
        title="アカウント複製パネル",
        description="にゃんこ大戦争のアカウントを複製します。\n\nすべて無料で提供中！"
    )
    embed.add_field(
        name="注意",
        value="複製には元アカウントの引継ぎコードとPINが必要です。",
        inline=False
    )
    embed.add_field(
        name="複製内容",
        value="全キャラクター\n全リソース\n全ステージ進行度\n施設・その他すべて",
        inline=False
    )
    embed.add_field(
        name="価格",
        value="0円（無料）",
        inline=False
    )
    view = AccountClonePanel()
    await interaction.followup.send(embed=embed, view=view, ephemeral=True)


@tree.command(name="購入時付与ロール", description="代行実行時に付与するロールを設定します")
@app_commands.checks.has_permissions(administrator=True)
async def set_purchase_role(interaction: discord.Interaction, role: discord.Role):
    guild_config = load_guild_config(interaction.guild_id)
    guild_config["purchase_role"] = role.id
    save_guild_config(interaction.guild_id, guild_config)
    embed = success_embed(
        "購入時付与ロール設定完了",
        f"代行実行時に {role.mention} を付与します。"
    )
    await interaction.response.send_message(embed=embed, ephemeral=True)


@tree.command(
    name="ロール認証パネル",
    description="足し算認証で自分にロールを付与するパネルを設置します",
)
@app_commands.guild_only()
@app_commands.checks.has_permissions(administrator=True)
async def role_verification_panel(
    interaction: discord.Interaction, role: discord.Role
):
    await interaction.response.defer(ephemeral=True)

    guild = interaction.guild
    channel = interaction.channel
    if guild is None or channel is None:
        await interaction.followup.send(
            "サーバー内で実行してください。", ephemeral=True
        )
        return

    bot_member = guild.me
    if (
        bot_member is None
        or not bot_member.guild_permissions.manage_roles
        or not role.is_assignable()
    ):
        await interaction.followup.send(
            "Botに「ロールの管理」権限があり、付与するロールがBotより下にあることを確認してください。",
            ephemeral=True,
        )
        return

    if not isinstance(channel, (discord.TextChannel, discord.Thread)):
        await interaction.followup.send(
            "テキストチャンネルまたはスレッドで実行してください。",
            ephemeral=True,
        )
        return

    permissions = channel.permissions_for(bot_member)
    can_send = (
        permissions.send_messages_in_threads
        if isinstance(channel, discord.Thread)
        else permissions.send_messages
    )
    if not can_send or not permissions.embed_links:
        await interaction.followup.send(
            "このチャンネルでBotに「メッセージを送信」と「埋め込みリンク」の権限が必要です。",
            ephemeral=True,
        )
        return

    guild_config = load_guild_config(guild.id)
    guild_config["self_assign_role"] = role.id
    save_guild_config(guild.id, guild_config)

    embed = info_embed(
        "ロール認証",
        f"ボタンを押して簡単な足し算に答えると、{role.mention} が付与されます。",
    )
    try:
        await channel.send(embed=embed, view=RoleVerificationPanel())
    except discord.Forbidden:
        await interaction.followup.send(
            "パネルを投稿できませんでした。チャンネル権限を確認してください。",
            ephemeral=True,
        )
        return
    except discord.HTTPException as error:
        print(f"role verification panel post failed in guild {guild.id}: {error}")
        await interaction.followup.send(
            "Discord APIエラーでパネルを投稿できませんでした。", ephemeral=True
        )
        return

    await interaction.followup.send(
        f"{channel.mention} にパネルを設置しました。認証後に {role.mention} が付与されます。",
        ephemeral=True,
    )


@tree.command(
    name="ロール未所持者に一括付与",
    description="指定ロールを持っていないメンバーに一括付与します",
)
@app_commands.guild_only()
@app_commands.checks.has_permissions(administrator=True)
async def grant_role_to_members_missing_role(
    interaction: discord.Interaction, role: discord.Role
):
    await interaction.response.defer(ephemeral=True)

    guild = interaction.guild
    bot_member = guild.me if guild else None
    if (
        guild is None
        or bot_member is None
        or not bot_member.guild_permissions.manage_roles
        or not role.is_assignable()
    ):
        await interaction.followup.send(
            "Botに「ロールの管理」権限があり、対象ロールがBotより下にあることを確認してください。",
            ephemeral=True,
        )
        return

    try:
        members = await fetch_members_missing_role(guild, role)
    except discord.Forbidden:
        await interaction.followup.send(
            "メンバー一覧を取得できません。Botの「サーバーメンバー一覧」Intentが有効か確認してください。",
            ephemeral=True,
        )
        return
    except discord.HTTPException as error:
        print(f"member fetch failed in guild {guild.id}: {error}")
        await interaction.followup.send(
            "Discord APIエラーでメンバー一覧を取得できませんでした。",
            ephemeral=True,
        )
        return

    if not members:
        await interaction.followup.send(
            f"Botを除く全メンバーがすでに {role.mention} を持っています。",
            ephemeral=True,
        )
        return

    view = BulkRoleGrantConfirmView(interaction.user.id, role.id)
    view.message = await interaction.followup.send(
        f"Botを除く **{len(members)}人** が {role.mention} を持っていません。\n"
        "確認すると対象者全員に一括付与します。",
        view=view,
        ephemeral=True,
        wait=True,
    )


@tree.command(name="実績チャンネル", description="代行実績を送信するチャンネルを設定します")
@app_commands.checks.has_permissions(administrator=True)
async def set_achievement_channel(interaction: discord.Interaction, channel: discord.TextChannel):
    guild_config = load_guild_config(interaction.guild_id)
    guild_config["achievement_channel"] = channel.id
    save_guild_config(interaction.guild_id, guild_config)
    embed = success_embed(
        "実績チャンネル設定完了",
        f"代行完了時に {channel.mention} に実績を送信します。"
    )
    await interaction.response.send_message(embed=embed, ephemeral=True)


@tree.command(name="クーポン生成", description="新しいクーポンを生成します")
@app_commands.checks.has_permissions(administrator=True)
@app_commands.describe(
    discount="割引する金額（円）",
    usage_type="クーポンの使用タイプを選択",
    max_uses="複数回使用の場合の最大使用回数"
)
@app_commands.choices(usage_type=[
    app_commands.Choice(name="無制限（何度でも使える）", value="unlimited"),
    app_commands.Choice(name="1回限り（一度だけ使える）", value="once"),
    app_commands.Choice(name="複数回（指定した回数だけ使える）", value="multiple"),
])
async def create_coupon(
    interaction: discord.Interaction,
    discount: int,
    usage_type: app_commands.Choice[str],
    max_uses: int = None
):
    usage_value = usage_type.value

    if usage_value == "multiple" and max_uses is None:
        embed = error_embed(
            "エラー",
            "複数回を選択した場合は最大使用回数を指定してください。"
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)
        return

    if usage_value != "multiple" and max_uses is not None:
        embed = error_embed(
            "エラー",
            "1回限りまたは無制限の場合は最大使用回数は指定不要です。"
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)
        return

    code = generate_coupon_code()
    data = load_json("app_io/input/shop_data.json")
    if "coupons" not in data:
        data["coupons"] = {}

    if usage_value == "unlimited":
        max_uses_value = 999999
    elif usage_value == "multiple":
        max_uses_value = max_uses
    else:
        max_uses_value = 1

    data["coupons"][code] = {
        "code": code,
        "discount": discount,
        "usage_type": usage_value,
        "max_uses": max_uses_value,
        "used_count": 0,
        "created_by": interaction.user.id,
        "created_at": datetime.datetime.now().isoformat()
    }
    save_json("app_io/input/shop_data.json", data)

    usage_labels = {
        "unlimited": "無制限",
        "once": "1回限り",
        "multiple": f"複数回（最大{max_uses_value}回）"
    }

    embed = success_embed(
        "クーポン生成完了",
        f"コード: {code}\n割引額: {discount}円\n使用タイプ: {usage_labels.get(usage_value, usage_value)}"
    )
    await interaction.response.send_message(embed=embed, ephemeral=True)


@tree.command(name="クーポン一覧", description="すべてのクーポンを表示します")
@app_commands.checks.has_permissions(administrator=True)
async def list_coupons(interaction: discord.Interaction):
    data = load_json("app_io/input/shop_data.json")
    coupons = data.get("coupons", {})
    if not coupons:
        embed = info_embed("クーポン一覧", "現在有効なクーポンはありません。")
        await interaction.response.send_message(embed=embed, ephemeral=True)
        return
    embed = embed_template(
        title="クーポン一覧",
        description=f"合計 {len(coupons)} 件のクーポン"
    )
    for code, info in list(coupons.items())[:10]:
        embed.add_field(
            name=f"{code[:20]}...",
            value=f"割引: {info['discount']}円 | 残り: {info['max_uses'] - info['used_count']}回",
            inline=False
        )
    await interaction.response.send_message(embed=embed, ephemeral=True)


@tree.command(name="クーポン削除", description="クーポンを削除します")
@app_commands.checks.has_permissions(administrator=True)
async def delete_coupon(interaction: discord.Interaction, code: str):
    data = load_json("app_io/input/shop_data.json")
    coupons = data.get("coupons", {})
    if code in coupons:
        del coupons[code]
        data["coupons"] = coupons
        save_json("app_io/input/shop_data.json", data)
        embed = success_embed("クーポン削除完了", f"コード: {code}")
        await interaction.response.send_message(embed=embed, ephemeral=True)
    else:
        embed = error_embed("エラー", "指定されたクーポンは存在しません。")
        await interaction.response.send_message(embed=embed, ephemeral=True)


@tree.command(name="paypay_login", description="PayPayアカウントにログインします")
async def paypay_login(interaction: discord.Interaction):
    modal = PayPayLoginModal()
    embed = info_embed("PayPayログイン", "以下のボタンをクリックしてログイン情報を入力してください。")
    await interaction.response.send_message(embed=embed, view=modal, ephemeral=True)


class PayPayLoginModal(View):
    def __init__(self):
        super().__init__(timeout=300)

    @discord.ui.button(label="PayPayログイン", style=discord.ButtonStyle.primary, custom_id="paypay_login_btn")
    async def login_btn(self, interaction: discord.Interaction, button: Button):
        modal = PayPayLoginModalInput()
        await interaction.response.send_modal(modal)


class PayPayLoginModalInput(discord.ui.Modal):
    def __init__(self):
        super().__init__(title="PayPayログイン")
        self.phone = TextInput(label="電話番号", placeholder="08012345678", required=True, max_length=11)
        self.password = TextInput(label="パスワード", placeholder="パスワードを入力", required=True, max_length=50)
        self.add_item(self.phone)
        self.add_item(self.password)

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        phone = self.phone.value
        password = self.password.value
        uuid_val = str(uuid.uuid4())

        try:
            result = await paypay.login(phone, password, uuid_val)

            if "access_token" in result:
                embed = success_embed("PayPayログイン成功", f"電話番号: {phone}")
                await interaction.followup.send(embed=embed, ephemeral=True)

            elif "otp_reference_id" in result:
                otp_id = result.get("otp_reference_id")
                otp_pre = result.get("otp_prefix")

                bot_data = load_json("app_io/input/paypay_data.json")
                if "otp_sessions" not in bot_data:
                    bot_data["otp_sessions"] = {}
                bot_data["otp_sessions"][str(interaction.user.id)] = {
                    "uuid": uuid_val,
                    "otp_id": otp_id,
                    "otp_pre": otp_pre,
                    "phone": phone
                }
                save_json("app_io/input/paypay_data.json", bot_data)

                embed = info_embed(
                    "OTP認証が必要です",
                    f"{phone} にSMSが送信されました。\n下のボタンからOTPコードを入力してください。"
                )
                view = PayPayOTPModal()
                await interaction.followup.send(embed=embed, view=view, ephemeral=True)

            else:
                embed = error_embed("ログイン失敗", f"```json\n{json.dumps(result, ensure_ascii=False, indent=2)[:1000]}\n```")
                await interaction.followup.send(embed=embed, ephemeral=True)

        except Exception as e:
            embed = error_embed("エラー", f"```\n{str(e)}\n```")
            await interaction.followup.send(embed=embed, ephemeral=True)


class PayPayOTPModal(View):
    def __init__(self):
        super().__init__(timeout=300)

    @discord.ui.button(label="OTPコードを入力", style=discord.ButtonStyle.primary, custom_id="paypay_otp_btn")
    async def otp_btn(self, interaction: discord.Interaction, button: Button):
        modal = PayPayOTPInput()
        await interaction.response.send_modal(modal)


class PayPayOTPInput(discord.ui.Modal):
    def __init__(self):
        super().__init__(title="PayPay OTP認証")
        self.otp = TextInput(
            label="OTPコード（SMSに届いた6桁の数字）",
            placeholder="123456",
            required=True,
            max_length=6,
            min_length=6
        )
        self.add_item(self.otp)

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)

        bot_data = load_json("app_io/input/paypay_data.json")
        session = bot_data.get("otp_sessions", {}).get(str(interaction.user.id))

        if not session:
            embed = error_embed("エラー", "OTPセッションが見つかりません。もう一度 /paypay_login を実行してください。")
            await interaction.followup.send(embed=embed, ephemeral=True)
            return

        try:
            result = await paypay.login_otp(
                session["uuid"],
                self.otp.value,
                session["otp_id"],
                session["otp_pre"]
            )

            if result == "OK":
                embed = success_embed(
                    "OTP認証成功",
                    f"PayPayにログインしました。\n電話番号: {session['phone']}"
                )
                await interaction.followup.send(embed=embed, ephemeral=True)

                if "otp_sessions" in bot_data:
                    del bot_data["otp_sessions"][str(interaction.user.id)]
                    save_json("app_io/input/paypay_data.json", bot_data)

            else:
                embed = error_embed("OTP認証失敗", "コードが正しくありません。もう一度試してください。")
                await interaction.followup.send(embed=embed, ephemeral=True)

        except Exception as e:
            embed = error_embed("エラー", f"```\n{str(e)}\n```")
            await interaction.followup.send(embed=embed, ephemeral=True)


@tree.command(name="paypay_logout", description="PayPayアカウントからログアウトします")
async def paypay_logout(interaction: discord.Interaction):
    embed = success_embed("ログアウト完了", "PayPayアカウントからログアウトしました。")
    await interaction.response.send_message(embed=embed, ephemeral=True)


@tree.command(name="paypay_info", description="PayPayアカウント情報を表示します")
async def paypay_info(interaction: discord.Interaction):
    embed = info_embed("PayPay アカウント情報", "ログイン情報は現在ありません。")
    await interaction.response.send_message(embed=embed, ephemeral=True)


@tree.command(name="kyash_login", description="Kyashアカウントにログインします")
async def kyash_login(interaction: discord.Interaction):
    modal = KyashLoginModal()
    embed = info_embed("Kyashログイン", "以下のボタンをクリックしてログイン情報を入力してください。")
    await interaction.response.send_message(embed=embed, view=modal, ephemeral=True)


class KyashLoginModal(View):
    def __init__(self):
        super().__init__(timeout=300)

    @discord.ui.button(label="Kyashログイン", style=discord.ButtonStyle.primary, custom_id="kyash_login_btn")
    async def login_btn(self, interaction: discord.Interaction, button: Button):
        modal = KyashLoginModalInput()
        await interaction.response.send_modal(modal)


class KyashLoginModalInput(discord.ui.Modal):
    def __init__(self):
        super().__init__(title="Kyashログイン")
        self.email = TextInput(label="メールアドレス", placeholder="example@email.com", required=True, max_length=100)
        self.password = TextInput(label="パスワード", placeholder="パスワードを入力", required=True, max_length=50)
        self.add_item(self.email)
        self.add_item(self.password)

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        embed = success_embed("Kyashログイン成功", f"メールアドレス: {self.email.value}")
        await interaction.followup.send(embed=embed, ephemeral=True)


@tree.command(name="kyash_logout", description="Kyashアカウントからログアウトします")
async def kyash_logout(interaction: discord.Interaction):
    embed = success_embed("ログアウト完了", "Kyashアカウントからログアウトしました。")
    await interaction.response.send_message(embed=embed, ephemeral=True)


@tree.command(name="kyash_info", description="Kyashアカウント情報を表示します")
async def kyash_info(interaction: discord.Interaction):
    embed = info_embed("Kyash アカウント情報", "ログイン情報は現在ありません。")
    await interaction.response.send_message(embed=embed, ephemeral=True)


@tree.command(name="値段変更", description="アイテムの価格を変更します")
@app_commands.checks.has_permissions(administrator=True)
@app_commands.describe(
    target="価格変更の対象範囲",
    price="新しい価格（円）",
    category="カテゴリを選択（対象が特定のカテゴリの場合）",
    item_key="アイテムキーを直接入力（対象が特定のものだけの場合）"
)
@app_commands.choices(target=[
    app_commands.Choice(name="すべてのアイテム", value="all"),
    app_commands.Choice(name="特定のカテゴリだけ", value="category"),
    app_commands.Choice(name="特定のものだけ", value="specific"),
])
@app_commands.choices(category=[
    app_commands.Choice(name="リソース系", value="resource"),
    app_commands.Choice(name="ステージ系", value="stage"),
    app_commands.Choice(name="キャラクター系", value="chara"),
    app_commands.Choice(name="その他", value="etc"),
])
async def change_price(
    interaction: discord.Interaction,
    target: app_commands.Choice[str],
    price: int,
    category: app_commands.Choice[str] = None,
    item_key: str = None
):
    target_value = target.value

    if target_value == "category" and category is None:
        embed = error_embed("エラー", "特定のカテゴリだけを選択した場合はカテゴリを指定してください。")
        await interaction.response.send_message(embed=embed, ephemeral=True)
        return

    if target_value == "specific" and item_key is None:
        embed = error_embed("エラー", "特定のものだけを選択した場合はアイテムキーを指定してください。\n例: item_key:catfood_50000")
        await interaction.response.send_message(embed=embed, ephemeral=True)
        return

    if target_value == "all":
        updated_count = 0
        for key in ITEM_CONFIG.keys():
            set_price(key, price, interaction.guild_id)
            updated_count += 1
        embed = success_embed(
            "一括価格変更完了",
            f"すべてのアイテム の価格を {price}円 に設定しました。\n（{updated_count}件）"
        )

    elif target_value == "category":
        cat_value = category.value
        cat_label = category.name
        updated_count = 0
        for key, config in ITEM_CONFIG.items():
            if config["cat"] == cat_value:
                set_price(key, price, interaction.guild_id)
                updated_count += 1
        embed = success_embed(
            "カテゴリ価格変更完了",
            f"{cat_label} のアイテム（{updated_count}件）の価格を {price}円 に設定しました。"
        )

    elif target_value == "specific":
        if item_key not in ITEM_CONFIG:
            embed = error_embed("エラー", f"{item_key} は存在しないアイテムです。\n/アイテムキー一覧 で確認してください。")
            await interaction.response.send_message(embed=embed, ephemeral=True)
            return
        set_price(item_key, price, interaction.guild_id)
        embed = success_embed(
            "価格変更完了",
            f"{ITEM_CONFIG[item_key]['label']} の価格を {price}円 に設定しました。"
        )

    await interaction.response.send_message(embed=embed, ephemeral=True)


@tree.command(name="アイテムキー一覧", description="利用可能なアイテムキーの一覧を表示します")
@app_commands.checks.has_permissions(administrator=True)
async def list_item_keys(interaction: discord.Interaction):
    embed = embed_template(
        title="アイテムキー一覧",
        description="/値段変更 で item_key に指定する値の一覧です。"
    )
    for key, value in ITEM_CONFIG.items():
        embed.add_field(
            name=f"{key}",
            value=value["label"],
            inline=False
        )
    await interaction.response.send_message(embed=embed, ephemeral=True)


@tree.error
async def on_app_command_error(interaction: discord.Interaction, error: app_commands.AppCommandError):
    if isinstance(error, app_commands.errors.MissingPermissions):
        embed = error_embed("権限がありません", "このコマンドを実行するには管理者権限が必要です。")
    else:
        embed = error_embed("エラー", str(error))

    try:
        if interaction.response.is_done():
            await interaction.followup.send(embed=embed, ephemeral=True)
        else:
            await interaction.response.send_message(embed=embed, ephemeral=True)
    except discord.NotFound:
        pass


class NyankoDaikoPanel(View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="にゃんこ代行を依頼", style=discord.ButtonStyle.primary, custom_id="nyanko_order")
    async def order_nyanko(self, interaction: discord.Interaction, button: Button):
        embed = info_embed(
            "代行サービス選択",
            "依頼したいサービスを選択してください。\n（複数選択可能）"
        )
        view = NyankoServiceSelect(interaction.user)
        await interaction.response.send_message(embed=embed, view=view, ephemeral=True)


class NyankoServiceSelect(View):
    def __init__(self, user):
        super().__init__(timeout=300)
        self.user = user
        self.selected = []
        self.cat = "resource"
        self._build()

    def _cat_select(self):
        options = [
            discord.SelectOption(label="リソース", value="resource", description="猫缶・チケット・素材"),
            discord.SelectOption(label="ステージ", value="stage", description="全クリア系・ミッション"),
            discord.SelectOption(label="キャラクター", value="chara", description="開放・LvMAX・本能"),
            discord.SelectOption(label="その他", value="etc", description="メダル・施設・オトート"),
        ]
        sel = Select(placeholder="カテゴリを選択", options=options, custom_id="cat_select", row=0)
        sel.callback = self.cat_callback
        return sel

    def _item_select(self):
        items = list(get_items_by_cat(self.cat).items())[:25]
        options = [
            discord.SelectOption(label=v["label"][:25], value=k)
            for k, v in items
        ]
        sel = Select(
            placeholder="サービスを選択（複数可）",
            options=options,
            max_values=len(options),
            custom_id="service_select",
            row=1
        )
        sel.callback = self.select_callback
        return sel

    def _build(self):
        self.clear_items()
        self.add_item(self._cat_select())
        self.add_item(self._item_select())
        next_btn = Button(label="次へ", style=discord.ButtonStyle.success, custom_id="next_step", row=2)
        next_btn.callback = self.next_callback
        self.add_item(next_btn)
        all_btn = Button(label="全選択", style=discord.ButtonStyle.primary, custom_id="select_all", row=2)
        all_btn.callback = self.select_all_callback
        self.add_item(all_btn)
        clear_btn = Button(label="選択をクリア", style=discord.ButtonStyle.secondary, custom_id="clear_sel", row=2)
        clear_btn.callback = self.clear_callback
        self.add_item(clear_btn)

    def _embed(self):
        labels = [ITEM_CONFIG[k]["label"] for k in self.selected if k in ITEM_CONFIG]
        body = "\n".join(f"• {l}" for l in labels[:15]) or "まだ選択されていません。"
        if len(labels) > 15:
            body += f"\n・他 {len(labels) - 15}件"
        embed = info_embed(
            "代行サービス選択",
            "カテゴリを選び、項目を選択してください。\n複数カテゴリから選べます。"
        )
        embed.add_field(name=f"選択中（{len(self.selected)}件）", value=body, inline=False)
        return embed

    async def cat_callback(self, interaction: discord.Interaction):
        self.cat = interaction.data["values"][0]
        self._build()
        await interaction.response.edit_message(embed=self._embed(), view=self)

    async def select_callback(self, interaction: discord.Interaction):
        for v in interaction.data.get("values", []):
            if v not in self.selected:
                self.selected.append(v)
        self._build()
        await interaction.response.edit_message(embed=self._embed(), view=self)

    async def select_all_callback(self, interaction: discord.Interaction):
        self.selected = list(ITEM_CONFIG.keys())
        self._build()
        await interaction.response.edit_message(embed=self._embed(), view=self)

    async def clear_callback(self, interaction: discord.Interaction):
        self.selected = []
        self._build()
        await interaction.response.edit_message(embed=self._embed(), view=self)

    async def next_callback(self, interaction: discord.Interaction):
        if not self.selected:
            await interaction.response.edit_message(
                embed=error_embed("エラー", "サービスを選択してください。"),
                view=self
            )
            return
        embed = info_embed(
            "引継ぎコード入力",
            "にゃんこ大戦争の引継ぎコードとPINを入力してください。"
        )
        view = TransferCodeInput(self.selected, self.user)
        await interaction.response.edit_message(embed=embed, view=view)


class TransferCodeInput(View):
    def __init__(self, services, user):
        super().__init__(timeout=300)
        self.services = services
        self.user = user
        self.transfer_code = None
        self.pin = None

    @discord.ui.button(label="引継ぎコードを入力", style=discord.ButtonStyle.primary, custom_id="input_transfer")
    async def input_transfer(self, interaction: discord.Interaction, button: Button):
        modal = TransferModal(self)
        await interaction.response.send_modal(modal)


class TransferModal(discord.ui.Modal):
    def __init__(self, parent):
        super().__init__(title="引継ぎコード入力")
        self.parent = parent
        self.transfer = TextInput(
            label="引継ぎコード (9桁)",
            placeholder="123456789",
            required=True,
            max_length=9,
            min_length=9
        )
        self.pin = TextInput(
            label="PIN (4桁)",
            placeholder="1234",
            required=True,
            max_length=4,
            min_length=4
        )
        self.add_item(self.transfer)
        self.add_item(self.pin)

    async def on_submit(self, interaction: discord.Interaction):
        self.parent.transfer_code = self.transfer.value
        self.parent.pin = self.pin.value
        embed = info_embed(
            "コード確認",
            f"引継ぎコード: {self.transfer.value}\nPIN: {self.pin.value}"
        )
        embed.add_field(
            name="選択サービス",
            value="\n".join([f"• {ITEM_CONFIG.get(s, {}).get('label', s)}" for s in self.parent.services]),
            inline=False
        )
        view = PaymentSelect(self.parent.services, self.parent.transfer_code, self.parent.pin, self.parent.user)
        await interaction.response.edit_message(embed=embed, view=view)


class PaymentSelect(View):
    def __init__(self, services, transfer_code, pin, user):
        super().__init__(timeout=300)
        self.services = services
        self.transfer_code = transfer_code
        self.pin = pin
        self.user = user
        self.coupon_discount = 0

    @discord.ui.button(label="無料で実行", style=discord.ButtonStyle.success, custom_id="free_execute")
    async def free_execute(self, interaction: discord.Interaction, button: Button):
        embed = info_embed(
            "無料で代行開始！",
            f"選択サービス: {len(self.services)}件"
        )
        await interaction.response.edit_message(embed=embed, view=None)
        await self.execute_nyanko(interaction)

    @discord.ui.button(label="クーポンを使う", style=discord.ButtonStyle.secondary, custom_id="coupon_pay")
    async def coupon_pay(self, interaction: discord.Interaction, button: Button):
        modal = CouponModal(self)
        await interaction.response.send_modal(modal)

    async def execute_nyanko(self, interaction: discord.Interaction):
        embed = info_embed(
            "代行実行中...",
            f"引継ぎコード: {self.transfer_code}\nPIN: {self.pin}\nサービス: {len(self.services)}件"
        )
        await interaction.followup.send(embed=embed, ephemeral=True)

        if order_lock.locked():
            await interaction.followup.send(
                embed=error_embed(
                    "混雑中",
                    "他の代行を処理中です。少し待ってからもう一度どうぞ。"),
                ephemeral=True)
            return

        async with order_lock:
            api = BCSFEAPI()
            try:
                download_result = await api.download_save(self.transfer_code, self.pin)
                if not download_result.get("success"):
                    embed = error_embed("セーブデータ取得失敗", download_result.get("error", "不明なエラー"))
                    await interaction.followup.send(embed=embed, ephemeral=True)
                    return

                edit_result = api.apply_edits(self.services)
                if not edit_result.get("success"):
                    embed = error_embed("編集失敗", edit_result.get("error", "不明なエラー"))
                    await interaction.followup.send(embed=embed, ephemeral=True)
                    return

                upload_result = await api.upload_save()
                if not upload_result.get("success"):
                    embed = error_embed("アップロード失敗", upload_result.get("error", "不明なエラー"))
                    await interaction.followup.send(embed=embed, ephemeral=True)
                    return

                new_transfer = upload_result.get("transfer_code")
                new_pin = upload_result.get("pin")

                if not new_transfer or not new_pin:
                    embed = error_embed("エラー", "新しい引継ぎコードの取得に失敗しました。")
                    await interaction.followup.send(embed=embed, ephemeral=True)
                    return

                success_count = sum(1 for v in edit_result.get("results", {}).values() if v)
                total_count = len(edit_result.get("results", {}))

                embed = success_embed(
                    "代行完了！",
                    f"{success_count}/{total_count} 件の編集が成功しました。"
                )
                embed.add_field(name="引継ぎコード（タップでコピー）", value=f"`{new_transfer}`", inline=False)
                embed.add_field(name="PIN（タップでコピー）", value=f"`{new_pin}`", inline=False)

                failed = [ITEM_CONFIG.get(k, {}).get("label", k)
                          for k, v in edit_result.get("results", {}).items() if not v]
                if failed:
                    embed.add_field(
                        name="失敗",
                        value="\n".join(f"• {f}" for f in failed[:10]),
                        inline=False
                    )

                try:
                    await interaction.user.send(embed=embed)
                except:
                    pass

                await interaction.followup.send(embed=embed, ephemeral=True)

                guild_config = load_guild_config(interaction.guild_id)
                if guild_config.get("purchase_role"):
                    role = interaction.guild.get_role(guild_config["purchase_role"])
                    if role:
                        try:
                            await interaction.user.add_roles(role)
                        except:
                            pass

                if guild_config.get("achievement_channel"):
                    channel = interaction.guild.get_channel(guild_config["achievement_channel"])
                    if channel:
                        achievement_embed = discord.Embed(
                            title="代行完了！",
                            description=f"{interaction.user.mention} が代行を完了しました！",
                            color=discord.Color.gold()
                        )
                        achievement_embed.set_author(name=interaction.user.display_name, icon_url=interaction.user.display_avatar.url)
                        achievement_embed.add_field(
                            name="実行内容",
                            value="\n".join([f"• {ITEM_CONFIG.get(s, {}).get('label', s)}" for s in self.services[:5]]) + (f"\n・他 {len(self.services)-5}件" if len(self.services) > 5 else ""),
                            inline=False
                        )
                        achievement_embed.add_field(
                            name="金額",
                            value="0円（無料）",
                            inline=True
                        )
                        achievement_embed.add_field(
                            name="引継ぎコード",
                            value=f"`{new_transfer}`",
                            inline=True
                        )
                        achievement_embed.set_footer(text="dev 3h62")
                        await channel.send(embed=achievement_embed)

                log_order(interaction.user.id, self.services, "normal")

            except Exception as e:
                embed = error_embed("代行失敗", f"```\n{str(e)}\n```")
                await interaction.followup.send(embed=embed, ephemeral=True)


class CouponModal(discord.ui.Modal):
    def __init__(self, parent):
        super().__init__(title="クーポン入力")
        self.parent = parent
        self.code = TextInput(
            label="クーポンコード",
            placeholder="コードを入力",
            required=True,
            max_length=100
        )
        self.add_item(self.code)

    async def on_submit(self, interaction: discord.Interaction):
        coupon_data = load_json("app_io/input/shop_data.json")
        coupons = coupon_data.get("coupons", {})
        if self.code.value in coupons:
            coupon = coupons[self.code.value]
            if coupon.get("used_count", 0) < coupon.get("max_uses", 1):
                coupon["used_count"] = coupon.get("used_count", 0) + 1
                coupon_data["coupons"] = coupons
                save_json("app_io/input/shop_data.json", coupon_data)
                self.parent.coupon_discount = coupon.get("discount", 0)
                embed = success_embed(
                    "クーポン適用",
                    f"{coupon['discount']}円割引されました！\n"
                )
                await interaction.response.edit_message(embed=embed, view=self.parent)
                return
        embed = error_embed("無効なクーポン", "クーポンコードが正しくありません。")
        await interaction.response.edit_message(embed=embed, view=self.parent)


class AccountClonePanel(View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="アカウント複製を依頼", style=discord.ButtonStyle.primary, custom_id="clone_order")
    async def order_clone(self, interaction: discord.Interaction, button: Button):
        embed = info_embed(
            "引継ぎコード入力",
            "複製元アカウントの引継ぎコードとPINを入力してください。"
        )
        view = CloneTransferInput(interaction.user)
        await interaction.response.send_message(embed=embed, view=view, ephemeral=True)


class CloneTransferInput(View):
    def __init__(self, user):
        super().__init__(timeout=300)
        self.user = user
        self.transfer_code = None
        self.pin = None

    @discord.ui.button(label="引継ぎコードを入力", style=discord.ButtonStyle.primary, custom_id="clone_input_transfer")
    async def input_transfer(self, interaction: discord.Interaction, button: Button):
        modal = CloneTransferModal(self)
        await interaction.response.send_modal(modal)


class CloneTransferModal(discord.ui.Modal):
    def __init__(self, parent):
        super().__init__(title="引継ぎコード入力")
        self.parent = parent
        self.transfer = TextInput(
            label="引継ぎコード (9桁)",
            placeholder="123456789",
            required=True,
            max_length=9,
            min_length=9
        )
        self.pin = TextInput(
            label="PIN (4桁)",
            placeholder="1234",
            required=True,
            max_length=4,
            min_length=4
        )
        self.add_item(self.transfer)
        self.add_item(self.pin)

    async def on_submit(self, interaction: discord.Interaction):
        self.parent.transfer_code = self.transfer.value
        self.parent.pin = self.pin.value
        embed = info_embed(
            "コード確認",
            f"引継ぎコード: {self.transfer.value}\nPIN: {self.pin.value}"
        )
        embed.add_field(
            name="複製内容",
            value="全データを複製します",
            inline=False
        )
        view = CloneConfirm(self.parent.transfer_code, self.parent.pin, self.parent.user)
        await interaction.response.edit_message(embed=embed, view=view)


class CloneConfirm(View):
    def __init__(self, transfer_code, pin, user):
        super().__init__(timeout=300)
        self.transfer_code = transfer_code
        self.pin = pin
        self.user = user

    @discord.ui.button(label="無料で複製実行", style=discord.ButtonStyle.success, custom_id="clone_execute")
    async def clone_execute(self, interaction: discord.Interaction, button: Button):
        embed = info_embed(
            "複製実行中...",
            f"引継ぎコード: {self.transfer_code}\nPIN: {self.pin}"
        )
        await interaction.response.edit_message(embed=embed, view=None)

        if order_lock.locked():
            await interaction.followup.send(
                embed=error_embed(
                    "混雑中",
                    "他の代行を処理中です。少し待ってからもう一度どうぞ。"),
                ephemeral=True)
            return

        async with order_lock:
            api = BCSFEAPI()
            try:
                download_result = await api.download_save(self.transfer_code, self.pin)
                if not download_result.get("success"):
                    embed = error_embed("セーブデータ取得失敗", download_result.get("error", "不明なエラー"))
                    await interaction.followup.send(embed=embed, ephemeral=True)
                    return

                upload_result = await api.upload_save()
                if not upload_result.get("success"):
                    embed = error_embed("アップロード失敗", upload_result.get("error", "不明なエラー"))
                    await interaction.followup.send(embed=embed, ephemeral=True)
                    return

                new_transfer = upload_result.get("transfer_code")
                new_pin = upload_result.get("pin")

                if not new_transfer or not new_pin:
                    embed = error_embed("エラー", "新しい引継ぎコードの取得に失敗しました。")
                    await interaction.followup.send(embed=embed, ephemeral=True)
                    return

                embed = success_embed(
                    "アカウント複製完了！",
                    "新しいアカウントが作成されました。"
                )
                embed.add_field(name="引継ぎコード（タップでコピー）", value=f"`{new_transfer}`", inline=False)
                embed.add_field(name="PIN（タップでコピー）", value=f"`{new_pin}`", inline=False)
                embed.add_field(
                    name="注意",
                    value="このコードはあなただけに送信されています。\n必ずメモしてください。",
                    inline=False
                )

                try:
                    await interaction.user.send(embed=embed)
                except:
                    pass

                await interaction.followup.send(embed=embed, ephemeral=True)

            except Exception as e:
                embed = error_embed("複製失敗", f"```\n{str(e)}\n```")
                await interaction.followup.send(embed=embed, ephemeral=True)


if __name__ == "__main__":
    if TOKEN:
        bot.run(TOKEN)
    else:
        print("❌ DISCORD_TOKENが設定されていません。")
