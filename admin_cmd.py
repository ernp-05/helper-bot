import re
import json
import time
import asyncio
import collections
import aiohttp
import discord
from discord import app_commands
from datetime import timedelta

BLACKLIST_FILE = 'blacklist.json'
BLACKLIST_LEVELS = ('low', 'high', 'mute', 'kick', 'ban')

ROLE_BUTTON_WINDOW = 600
ROLE_BUTTON_MAX_HITS = 2
ROLE_BUTTON_HITS = collections.defaultdict(collections.deque)
ROLE_BUTTON_RESET = {}

BUTTON_STYLES = {
    'primary': discord.ButtonStyle.primary,
    'secondary': discord.ButtonStyle.secondary,
    'success': discord.ButtonStyle.success,
    'danger': discord.ButtonStyle.danger,
}


def parse_hex_color(value):
    if value is None:
        return None
    v = value.strip().lstrip('#').lower()
    if len(v) != 6:
        return None
    if not re.fullmatch(r'[0-9a-f]{6}', v):
        return None
    return int(v, 16)


def normalize(content):
    if content is None:
        return ''
    s = content.strip()
    if not s.startswith('!'):
        return s
    s = s[1:].lstrip()
    return s.lower()


def split_quoted(text):
    if not text:
        return []
    result = []
    current = []
    in_quotes = False
    for ch in text:
        if ch == '"':
            in_quotes = not in_quotes
            if not in_quotes:
                result.append(''.join(current))
                current = []
            continue
        if ch == ' ' and not in_quotes:
            if current:
                result.append(''.join(current))
                current = []
            continue
        current.append(ch)
    if current:
        result.append(''.join(current))
    return result


def extract_message_link(text):
    if not text:
        return None
    m = re.fullmatch(
        r'https?://(?:www\.)?(?:discord\.com|discordapp\.com)/channels/(\d+)/(\d+)/(\d+)',
        text.strip(),
    )
    if not m:
        return None
    return int(m.group(1)), int(m.group(2)), int(m.group(3))


def parse_targets(guild, tokens):
    users = []
    roles = []
    for tok in tokens:
        t = tok.strip()
        m_user = re.fullmatch(r'<@!?(\d+)>', t)
        m_role = re.fullmatch(r'<@&(\d+)>', t)
        m_ch = re.fullmatch(r'<#(\d+)>', t)
        if m_user:
            member = guild.get_member(int(m_user.group(1)))
            if member is not None:
                users.append(member)
            continue
        if m_role:
            role = guild.get_role(int(m_role.group(1)))
            if role is not None:
                roles.append(role)
            continue
        if m_ch:
            continue
        if t.isdigit() and len(t) >= 15:
            uid = int(t)
            member = guild.get_member(uid)
            if member is not None:
                users.append(member)
                continue
            role = guild.get_role(uid)
            if role is not None:
                roles.append(role)
    return users, roles

class DynamicRoleButton(discord.ui.DynamicItem[discord.ui.Button], template=r'role_(?P<id>\d+)_(?P<style>primary|secondary|success|danger)(?:_(?P<type>addrem|add|rem|select))?(?:_(?P<emoji>.+))?'):
    def __init__(self, role_id: int, label: str = "Role", style: str = "primary", emoji: str = None, button_type: str = "addrem"):
        self.button_type = button_type if button_type in ("addrem", "add", "rem", "select") else "addrem"
        custom_id = f"role_{role_id}_{style}"
        if self.button_type != "addrem":
            custom_id += f"_{self.button_type}"
        if emoji:
            custom_id += f"_{emoji}"
        super().__init__(
            discord.ui.Button(
                style=BUTTON_STYLES.get(style, discord.ButtonStyle.primary),
                label=label[:80],
                emoji=emoji or None,
                custom_id=custom_id,
            )
        )
        self.role_id = role_id
        self.style_name = style
        self.emoji = emoji

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match: re.Match, /):
        role_id = int(match['id'])
        style = match['style'] or "primary"
        btype = match['type'] or "addrem"
        emoji = match['emoji'] or None
        label = item.label or "Role"
        return cls(role_id, label, style, emoji, btype)

    async def callback(self, interaction: discord.Interaction):
        guild = interaction.guild
        if guild is None:
            await interaction.response.send_message("❌", ephemeral=True)
            return
        key = (guild.id, interaction.user.id, self.role_id)
        now = time.time()
        reset_at = ROLE_BUTTON_RESET.get(key)
        if reset_at is not None and now >= reset_at:
            ROLE_BUTTON_HITS.pop(key, None)
            ROLE_BUTTON_RESET.pop(key, None)
            reset_at = None
        hits = ROLE_BUTTON_HITS[key]
        while hits and now - hits[0] > ROLE_BUTTON_WINDOW:
            hits.popleft()
        if reset_at is not None:
            return
        if len(hits) >= ROLE_BUTTON_MAX_HITS:
            reset_at = int(hits[0] + ROLE_BUTTON_WINDOW)
            ROLE_BUTTON_RESET[key] = reset_at
            await interaction.response.send_message(
                f"Error 429: wait <t:{reset_at}:R> to try again",
                ephemeral=True,
            )
            return
        hits.append(now)
        role = guild.get_role(self.role_id)
        if role is None:
            await interaction.response.send_message("❌ Role not found.", ephemeral=True)
            return
        me = guild.me
        if me is None or (not me.guild_permissions.administrator and not me.guild_permissions.manage_roles):
            await interaction.response.send_message("❌ I can't manage roles.", ephemeral=True)
            return
        if me.top_role.position <= role.position:
            await interaction.response.send_message("❌ That role is above my highest role.", ephemeral=True)
            return
        member = interaction.user
        if not isinstance(member, discord.Member):
            await interaction.response.send_message("❌", ephemeral=True)
            return

        btype = self.button_type

        if btype == "add":
            if role in member.roles:
                await interaction.response.send_message(f"ℹ️ You already have {role.mention}", ephemeral=True)
                return
            try:
                await member.add_roles(role, reason="Role button (add)")
                await interaction.response.send_message(f"➕ Added {role.mention}", ephemeral=True)
            except discord.Forbidden:
                await interaction.response.send_message("❌ I don't have permission to manage that role.", ephemeral=True)
            except Exception:
                await interaction.response.send_message("❌", ephemeral=True)
            return

        if btype == "rem":
            if role not in member.roles:
                await interaction.response.send_message(f"ℹ️ You don't have {role.mention}", ephemeral=True)
                return
            try:
                await member.remove_roles(role, reason="Role button (rem)")
                await interaction.response.send_message(f"➖ Removed {role.mention}", ephemeral=True)
            except discord.Forbidden:
                await interaction.response.send_message("❌ I don't have permission to manage that role.", ephemeral=True)
            except Exception:
                await interaction.response.send_message("❌", ephemeral=True)
            return

        if btype == "select":
            component = interaction.message.components if interaction.message else None
            select_roles = []
            if component:
                for row in component:
                    for child in row.children:
                        cid = getattr(child, "custom_id", None)
                        if not cid:
                            continue
                        m = re.fullmatch(r'role_(\d+)_(?:primary|secondary|success|danger)_select(?:_.+)?', cid)
                        if m:
                            rid = int(m.group(1))
                            r = guild.get_role(rid)
                            if r is not None:
                                select_roles.append(r)
            if role not in select_roles:
                select_roles.append(role)
            try:
                if role in member.roles:
                    await interaction.response.send_message(f"ℹ️ You already have {role.mention}", ephemeral=True)
                    return
                to_remove = [r for r in select_roles if r in member.roles and r != role]
                for r in to_remove:
                    try:
                        await member.remove_roles(r, reason="Role button (select)")
                    except Exception:
                        pass
                await member.add_roles(role, reason="Role button (select)")
                await interaction.response.send_message(f"➕ Selected {role.mention}", ephemeral=True)
            except discord.Forbidden:
                await interaction.response.send_message("❌ I don't have permission to manage that role.", ephemeral=True)
            except Exception:
                await interaction.response.send_message("❌", ephemeral=True)
            return

        try:
            if role in member.roles:
                await member.remove_roles(role, reason="Role button (toggle)")
                await interaction.response.send_message(f"➖ Removed {role.mention}", ephemeral=True)
            else:
                await member.add_roles(role, reason="Role button (toggle)")
                await interaction.response.send_message(f"➕ Added {role.mention}", ephemeral=True)
        except discord.Forbidden:
            await interaction.response.send_message("❌ I don't have permission to manage that role.", ephemeral=True)
        except Exception:
            await interaction.response.send_message("❌", ephemeral=True)

class RoleButtonsView(discord.ui.View):
    def __init__(self, role_labels, style="primary", emoji=None, button_type="addrem"):
        super().__init__(timeout=None)
        self.button_type = button_type if button_type in ("addrem", "add", "rem", "select") else "addrem"
        for role, label in role_labels[:25]:
            self.add_item(DynamicRoleButton(role.id, label, style, emoji, self.button_type))

class SendEmbModal(discord.ui.Modal):
    def __init__(self, color, channel, role_labels, button_style, button_emoji, pic_url, pic_pos, edit_target=None, edit_text_only=False, button_type="addrem"):
        super().__init__(title="Send embed")
        self.color = color
        self.channel = channel
        self.role_labels = role_labels
        self.button_style = button_style
        self.button_emoji = button_emoji
        self.pic_url = pic_url
        self.pic_pos = pic_pos
        self.edit_target = edit_target
        self.edit_text_only = edit_text_only
        self.button_type = button_type if button_type in ("addrem", "add", "rem", "select") else "addrem"

        default_title = ""
        default_text = ""
        default_footer = ""
        if edit_target is not None and edit_target.embeds:
            emb = edit_target.embeds[0]
            default_title = emb.title or ""
            default_text = emb.description or ""
            default_footer = emb.footer.text if emb.footer else ""

        self.title_input = discord.ui.TextInput(
            label="Title",
            style=discord.TextStyle.short,
            required=False,
            max_length=256,
            default=default_title,
        )
        self.text = discord.ui.TextInput(
            label="Text",
            style=discord.TextStyle.paragraph,
            required=True,
            max_length=4000,
            default=default_text,
        )
        self.footer = discord.ui.TextInput(
            label="Footer",
            style=discord.TextStyle.short,
            required=False,
            max_length=2048,
            default=default_footer,
        )
        self.add_item(self.title_input)
        self.add_item(self.text)
        self.add_item(self.footer)

    async def on_submit(self, interaction: discord.Interaction):
        embed = discord.Embed(
            title=str(self.title_input.value) if self.title_input.value else None,
            description=str(self.text.value),
            color=self.color,
        )
        if self.footer.value:
            embed.set_footer(text=str(self.footer.value))
        if self.pic_url:
            if self.pic_pos == "image":
                embed.set_image(url=self.pic_url)
            else:
                embed.set_thumbnail(url=self.pic_url)

        if self.edit_target is not None:
            view = None
            if not self.edit_text_only:
                view = RoleButtonsView(self.role_labels, self.button_style, self.button_emoji, self.button_type) if self.role_labels else None
            try:
                await self.edit_target.edit(embed=embed, view=view)
            except Exception:
                await interaction.response.send_message("❌ Could not edit message.", ephemeral=True)
                return
            await interaction.response.send_message("✅", ephemeral=True)
            return

        view = RoleButtonsView(self.role_labels, self.button_style, self.button_emoji, self.button_type) if self.role_labels else None
        try:
            await self.channel.send(embed=embed, view=view)
        except Exception:
            await interaction.response.send_message("❌ Could not send message.", ephemeral=True)
            return
        await interaction.response.send_message("✅", ephemeral=True)

class BlacklistView(discord.ui.View):
    def __init__(self, entries, page=0):
        super().__init__(timeout=120)
        self.entries = entries
        self.page = page
        self.per_page = 25

    def build_embed(self):
        total = len(self.entries)
        max_page = max(0, (total - 1) // self.per_page) if total else 0
        if self.page > max_page:
            self.page = max_page
        start = self.page * self.per_page
        chunk = self.entries[start:start + self.per_page]
        embed = discord.Embed(title="Blacklist", color=0x5865F2)
        if chunk:
            embed.description = "\n".join(f"`{w}` — **{lvl}**" for w, lvl in chunk)
        else:
            embed.description = "Empty."
        embed.set_footer(text=f"Page {self.page + 1}/{max_page + 1} · Total: {total}")
        return embed

    def update_buttons(self):
        total = len(self.entries)
        max_page = max(0, (total - 1) // self.per_page) if total else 0
        self.prev.disabled = self.page <= 0
        self.next.disabled = self.page >= max_page

    async def send_to(self, channel):
        self.update_buttons()
        await channel.send(embed=self.build_embed(), view=self)

    @discord.ui.button(label="Prev", style=discord.ButtonStyle.secondary)
    async def prev(self, interaction: discord.Interaction, button: discord.ui.Button):
        if self.page > 0:
            self.page -= 1
        self.update_buttons()
        await interaction.response.edit_message(embed=self.build_embed(), view=self)

    @discord.ui.button(label="Next", style=discord.ButtonStyle.secondary)
    async def next(self, interaction: discord.Interaction, button: discord.ui.Button):
        total = len(self.entries)
        max_page = max(0, (total - 1) // self.per_page) if total else 0
        if self.page < max_page:
            self.page += 1
        self.update_buttons()
        await interaction.response.edit_message(embed=self.build_embed(), view=self)


class ConfirmView(discord.ui.View):
    def __init__(self, timeout=30):
        super().__init__(timeout=timeout)
        self.value = None

    @discord.ui.button(label="Confirm", style=discord.ButtonStyle.danger)
    async def confirm(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.value = True
        await interaction.response.edit_message(content="✅", view=None)
        self.stop()

    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.secondary)
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.value = False
        await interaction.response.edit_message(content="❌ Cancelled.", view=None)
        self.stop()


class Actions:
    def __init__(self, bot):
        self.bot = bot
        self.blacklist = self._load_blacklist()

    def _load_blacklist(self):
        try:
            with open(BLACKLIST_FILE, 'r', encoding='utf-8') as f:
                data = json.load(f)
                if isinstance(data, dict):
                    return {str(k).lower(): str(v) for k, v in data.items()}
        except Exception:
            pass
        return {}

    def _save_blacklist(self):
        try:
            with open(BLACKLIST_FILE, 'w', encoding='utf-8') as f:
                json.dump(self.blacklist, f, ensure_ascii=False, indent=2)
        except Exception:
            pass

    def is_guild_owner(self, guild, user_id):
        if guild is None:
            return False
        return guild.owner_id == user_id

    def top_admin_role_position(self, guild):
        if guild is None:
            return -1
        best = -1
        for role in guild.roles:
            if role.permissions.administrator and role.position > best:
                best = role.position
        return best

    def is_effective_admin(self, member):
        if member is None or member.guild is None:
            return False
        if self.is_guild_owner(member.guild, member.id):
            return True
        p = member.guild_permissions
        has_admin = p.administrator
        has_manage_roles = p.manage_roles
        if not has_admin and not has_manage_roles:
            return False
        top_admin_pos = self.top_admin_role_position(member.guild)
        if top_admin_pos < 0:
            return has_admin
        actor_top = member.top_role.position if hasattr(member, 'top_role') else -1
        if actor_top <= top_admin_pos:
            return False
        return True

    def can_manage_channels(self, member):
        if member is None:
            return False
        if self.is_effective_admin(member):
            return True
        return member.guild_permissions.manage_channels

    def can_manage_roles(self, member):
        if member is None:
            return False
        if self.is_effective_admin(member):
            return True
        return member.guild_permissions.manage_roles

    def can_manage_messages(self, member):
        if member is None:
            return False
        if self.is_effective_admin(member):
            return True
        return member.guild_permissions.manage_messages

    def can_manage_nicknames(self, member):
        if member is None:
            return False
        if self.is_effective_admin(member):
            return True
        return member.guild_permissions.manage_nicknames

    def can_create_invite(self, member):
        if member is None:
            return False
        if self.is_effective_admin(member):
            return True
        return member.guild_permissions.create_instant_invite

    def can_moderate(self, member, perm_name):
        if member is None:
            return False
        if self.is_effective_admin(member):
            return True
        return getattr(member.guild_permissions, perm_name, False)

    def bot_can(self, guild, perm_name):
        if guild is None or guild.me is None:
            return False
        p = guild.me.guild_permissions
        if p.administrator:
            return True
        return getattr(p, perm_name, False)

    def can_act_on(self, actor, target, guild):
        if guild is None or target is None or actor is None:
            return False
        if target.id == self.bot.user.id:
            return False
        if target.id == actor.id:
            return False
        if not self.is_effective_admin(actor):
            actor_top = actor.top_role.position if hasattr(actor, 'top_role') else -1
            target_top = target.top_role.position if hasattr(target, 'top_role') else -1
            if actor_top <= target_top:
                return False
        bot_member = guild.me or guild.get_member(self.bot.user.id)
        if bot_member is None:
            return False
        target_top = target.top_role.position if hasattr(target, 'top_role') else -1
        if bot_member.top_role.position <= target_top:
            return False
        return True

    def level_perm_required(self, level):
        if level == 'mute':
            return 'moderate_members'
        if level == 'kick':
            return 'kick_members'
        if level == 'ban':
            return 'ban_members'
        return None

    def can_set_level(self, member, level):
        if member is None:
            return False
        if level in ('low', 'high'):
            return self.can_manage_messages(member)
        perm = self.level_perm_required(level)
        if perm is None:
            return False
        if self.is_effective_admin(member):
            return True
        return getattr(member.guild_permissions, perm, False)

    def parse_duration(self, token):
        if not token:
            return None
        token = token.strip().lower()
        pattern = re.compile(r'^(?:(\d+)d)?(?:(\d+)h)?(?:(\d+)m)?(?:(\d+)s)?$')
        m = pattern.match(token)
        if not m:
            return None
        if not any(m.groups()):
            return None
        days = int(m.group(1)) if m.group(1) else 0
        hours = int(m.group(2)) if m.group(2) else 0
        minutes = int(m.group(3)) if m.group(3) else 0
        seconds = int(m.group(4)) if m.group(4) else 0
        total = timedelta(days=days, hours=hours, minutes=minutes, seconds=seconds)
        if total.total_seconds() <= 0:
            return None
        if total > timedelta(days=28):
            total = timedelta(days=28)
        return total

    def highest_role_color(self, member):
        if member is None or not hasattr(member, 'roles'):
            return 0x5865F2
        best = None
        for role in member.roles:
            if role.color and role.color.value != 0:
                if best is None or role.position > best.position:
                    best = role
        if best is None:
            return 0x5865F2
        return best.color.value

    def member_type(self, guild, member):
        if member is None:
            return "None"
        if guild is not None and guild.owner_id == member.id:
            return "Owner"
        p = member.guild_permissions
        if self.is_effective_admin(member):
            return "Admin"
        if p.manage_messages or p.manage_channels or p.kick_members or p.ban_members:
            return "Mod"
        return "Member"

    async def apply_lock(self, channel, reason=None, target=None):
        try:
            if target is None:
                everyone = channel.guild.default_role
                overwrites = channel.overwrites
                ow = overwrites.get(everyone)
                if ow is None:
                    ow = discord.PermissionOverwrite()
                ow.send_messages = False
                await channel.set_permissions(everyone, overwrite=ow, reason=reason)
            else:
                ow = channel.overwrites_for(target)
                ow.send_messages = False
                await channel.set_permissions(target, overwrite=ow, reason=reason)
            return True
        except Exception:
            return False

    async def apply_open(self, channel, reason=None, target=None):
        try:
            if target is None:
                everyone = channel.guild.default_role
                overwrites = channel.overwrites
                ow = overwrites.get(everyone)
                if ow is None:
                    ow = discord.PermissionOverwrite()
                ow.send_messages = None
                await channel.set_permissions(everyone, overwrite=ow, reason=reason)
            else:
                ow = channel.overwrites_for(target)
                ow.send_messages = None
                await channel.set_permissions(target, overwrite=ow, reason=reason)
            return True
        except Exception:
            return False

    async def apply_hide(self, channel, reason=None, target=None):
        try:
            if target is None:
                everyone = channel.guild.default_role
                overwrites = channel.overwrites
                ow = overwrites.get(everyone)
                if ow is None:
                    ow = discord.PermissionOverwrite()
                ow.view_channel = False
                await channel.set_permissions(everyone, overwrite=ow, reason=reason)
            else:
                ow = channel.overwrites_for(target)
                ow.view_channel = False
                await channel.set_permissions(target, overwrite=ow, reason=reason)
            return True
        except Exception:
            return False

    async def apply_show(self, channel, reason=None, target=None):
        try:
            if target is None:
                everyone = channel.guild.default_role
                overwrites = channel.overwrites
                ow = overwrites.get(everyone)
                if ow is None:
                    ow = discord.PermissionOverwrite()
                ow.view_channel = None
                await channel.set_permissions(everyone, overwrite=ow, reason=reason)
            else:
                ow = channel.overwrites_for(target)
                ow.view_channel = None
                await channel.set_permissions(target, overwrite=ow, reason=reason)
            return True
        except Exception:
            return False

    async def apply_clone(self, source, target, reason=None):
        try:
            await target.edit(overwrites=source.overwrites, reason=reason)
            return True
        except Exception:
            return False

    async def apply_clone_category(self, source, category, reason=None):
        ok_any = False
        for ch in category.channels:
            if ch.id == source.id:
                continue
            if not isinstance(ch, discord.TextChannel):
                continue
            if await self.apply_clone(source, ch, reason):
                ok_any = True
        return ok_any

    async def apply_slowmode(self, channel, seconds, reason=None):
        try:
            await channel.edit(slowmode_delay=seconds, reason=reason)
            return True
        except Exception:
            return False

    async def apply_kick(self, member, reason):
        try:
            await member.kick(reason=reason)
            return True
        except Exception:
            return False

    async def apply_ban(self, member, reason):
        try:
            await member.ban(reason=reason)
            return True
        except Exception:
            return False

    async def apply_mute(self, member, duration, reason):
        try:
            await member.timeout(duration, reason=reason)
            return True
        except Exception:
            return False

    async def apply_unmute(self, member, reason=None):
        try:
            await member.timeout(None, reason=reason)
            return True
        except Exception:
            return False

    async def apply_unban(self, guild, user_id, reason):
        try:
            user = discord.Object(id=user_id)
            await guild.unban(user, reason=reason)
            return True
        except Exception:
            return False

    async def apply_blacklist_action(self, message, level):
        try:
            try:
                await message.delete()
            except Exception:
                pass
            if level == 'mute':
                try:
                    await message.author.timeout(timedelta(hours=6), reason="Blacklist filter")
                except Exception:
                    pass
            elif level == 'kick':
                try:
                    await message.author.kick(reason="Blacklist filter")
                except Exception:
                    pass
            elif level == 'ban':
                try:
                    await message.author.ban(reason="Blacklist filter", delete_message_days=0)
                except Exception:
                    pass
        except Exception:
            pass

    def check_blacklist(self, message):
        if message.guild is None:
            return None
        if message.author.id == self.bot.user.id:
            return None
        if not message.content:
            return None
        content = message.content.lower()
        author = message.author
        can_bypass = False
        if isinstance(author, discord.Member):
            can_bypass = self.can_manage_messages(author)
        for word, level in self.blacklist.items():
            if word and word in content:
                if level in ('low', 'mute', 'kick', 'ban') and can_bypass:
                    return None
                return level
        return None

    async def delete_block(self, channel, ids):
        ids = list(dict.fromkeys(ids))
        if not ids:
            return 0, 0
        deleted = failed = 0
        fresh = []
        old = []
        now = discord.utils.utcnow()
        for mid in ids:
            try:
                msg = await channel.fetch_message(mid)
            except Exception:
                failed += 1
                continue
            age = (now - msg.created_at).total_seconds()
            if age < 14 * 24 * 3600:
                fresh.append(msg)
            else:
                old.append(msg)
        if fresh:
            try:
                await channel.delete_messages(fresh)
                deleted += len(fresh)
            except discord.HTTPException:
                for msg in fresh:
                    try:
                        await msg.delete()
                        deleted += 1
                    except Exception:
                        failed += 1
            await asyncio.sleep(3)
        for msg in old:
            try:
                await msg.delete()
                deleted += 1
            except Exception:
                failed += 1
            await asyncio.sleep(2.5)
        return deleted, failed

class ChannelCommands:
    def __init__(self, tree, actions):
        self.tree = tree
        self.actions = actions
        self._setup_slash()

    def _can(self, member):
        return self.actions.can_manage_channels(member)

    def _bot_ok(self, guild):
        return self.actions.bot_can(guild, 'manage_channels')

    def _setup_slash(self):
        tree = self.tree
        group = app_commands.Group(
            name="channel",
            description="Channel management commands",
            default_permissions=discord.Permissions(manage_channels=True),
        )

        @group.command(name="hide", description="Hide a channel for everyone or specific users/roles")
        @app_commands.describe(channel="Channel ID (default: current)", targets="Space-separated user/role IDs or mentions")
        async def channel_hide(interaction: discord.Interaction, channel: str = None, targets: str = None):
            await self._slash_perm(interaction, channel, targets, 'hide')

        @group.command(name="show", description="Show a channel for everyone or specific users/roles")
        @app_commands.describe(channel="Channel ID (default: current)", targets="Space-separated user/role IDs or mentions")
        async def channel_show(interaction: discord.Interaction, channel: str = None, targets: str = None):
            await self._slash_perm(interaction, channel, targets, 'show')

        @group.command(name="lock", description="Lock a channel for everyone or specific users/roles")
        @app_commands.describe(channel="Channel ID (default: current)", targets="Space-separated user/role IDs or mentions")
        async def channel_lock(interaction: discord.Interaction, channel: str = None, targets: str = None):
            await self._slash_perm(interaction, channel, targets, 'lock')

        @group.command(name="open", description="Open a channel for everyone or specific users/roles")
        @app_commands.describe(channel="Channel ID (default: current)", targets="Space-separated user/role IDs or mentions")
        async def channel_open(interaction: discord.Interaction, channel: str = None, targets: str = None):
            await self._slash_perm(interaction, channel, targets, 'open')

        @group.command(name="rename", description="Rename a channel")
        @app_commands.describe(channel="Channel ID (default: current)", name="New name")
        async def channel_rename(interaction: discord.Interaction, name: str, channel: str = None):
            await interaction.response.defer(ephemeral=True)
            if not self._can(interaction.user) or not self._bot_ok(interaction.guild):
                await interaction.followup.send("❌", ephemeral=True)
                return
            target = self._resolve_channel(interaction, channel)
            if target is None:
                await interaction.followup.send("❌ Invalid channel.", ephemeral=True)
                return
            try:
                await target.edit(name=name, reason=f"Renamed by {interaction.user} (via bot)")
                await interaction.followup.send("✅", ephemeral=True)
            except Exception:
                await interaction.followup.send("❌", ephemeral=True)

        @group.command(name="cat", description="Move a channel to a category (or none)")
        @app_commands.describe(channel="Channel ID (default: current)", category="Category ID or 'none'")
        async def channel_cat(interaction: discord.Interaction, category: str, channel: str = None):
            await interaction.response.defer(ephemeral=True)
            if not self._can(interaction.user) or not self._bot_ok(interaction.guild):
                await interaction.followup.send("❌", ephemeral=True)
                return
            target = self._resolve_channel(interaction, channel)
            if target is None:
                await interaction.followup.send("❌ Invalid channel.", ephemeral=True)
                return
            cat = None
            if category.lower() not in ("none", "0"):
                try:
                    cat = interaction.guild.get_channel(int(category.strip('<#>')))
                except Exception:
                    cat = None
                if cat is None or not isinstance(cat, discord.CategoryChannel):
                    await interaction.followup.send("❌ Invalid category.", ephemeral=True)
                    return
            try:
                await target.edit(category=cat, reason=f"Moved by {interaction.user} (via bot)")
                await interaction.followup.send("✅", ephemeral=True)
            except Exception:
                await interaction.followup.send("❌", ephemeral=True)

        @group.command(name="move", description="Move a channel N positions (-1 up, 1 down, 0 no-op)")
        @app_commands.describe(channel="Channel ID (default: current)", offset="Number of positions")
        async def channel_move(interaction: discord.Interaction, offset: int, channel: str = None):
            await interaction.response.defer(ephemeral=True)
            if not self._can(interaction.user) or not self._bot_ok(interaction.guild):
                await interaction.followup.send("❌", ephemeral=True)
                return
            target = self._resolve_channel(interaction, channel)
            if target is None:
                await interaction.followup.send("❌ Invalid channel.", ephemeral=True)
                return
            ok = await self._move_channel(target, offset)
            await interaction.followup.send("✅" if ok else "❌", ephemeral=True)

        @group.command(name="new", description="Create a new channel copying current channel overwrites")
        @app_commands.describe(name="New channel name")
        async def channel_new(interaction: discord.Interaction, name: str):
            await interaction.response.defer(ephemeral=True)
            if not self._can(interaction.user) or not self._bot_ok(interaction.guild):
                await interaction.followup.send("❌", ephemeral=True)
                return
            src = interaction.channel
            if not isinstance(src, discord.TextChannel):
                await interaction.followup.send("❌ Current channel invalid.", ephemeral=True)
                return
            try:
                new_ch = await src.clone(name=name, reason=f"Created by {interaction.user} (via bot)")
                if src.category is not None:
                    pos = src.position + 1
                    try:
                        await new_ch.edit(position=pos)
                    except Exception:
                        pass
                await interaction.followup.send(f"✅ <#{new_ch.id}>", ephemeral=True)
            except Exception:
                await interaction.followup.send("❌", ephemeral=True)

        @group.command(name="delete", description="Delete a channel (with confirmation)")
        @app_commands.describe(channel="Channel ID (default: current)")
        async def channel_delete(interaction: discord.Interaction, channel: str = None):
            if not self._can(interaction.user) or not self._bot_ok(interaction.guild):
                await interaction.response.send_message("❌", ephemeral=True)
                return
            target = self._resolve_channel(interaction, channel)
            if target is None:
                await interaction.response.send_message("❌ Invalid channel.", ephemeral=True)
                return
            view = ConfirmView()
            await interaction.response.send_message(f"Delete <#{target.id}>?", view=view, ephemeral=True)
            await view.wait()
            if view.value:
                try:
                    await target.delete(reason=f"Deleted by {interaction.user} (via bot)")
                except Exception:
                    pass

        @group.command(name="reset", description="Recreate a channel (clone + delete) to clear history")
        @app_commands.describe(channel="Channel ID (default: current)")
        async def channel_reset(interaction: discord.Interaction, channel: str = None):
            if not self._can(interaction.user) or not self._bot_ok(interaction.guild):
                await interaction.response.send_message("❌", ephemeral=True)
                return
            target = self._resolve_channel(interaction, channel)
            if target is None:
                await interaction.response.send_message("❌ Invalid channel.", ephemeral=True)
                return
            view = ConfirmView()
            await interaction.response.send_message(f"Reset <#{target.id}>?", view=view, ephemeral=True)
            await view.wait()
            if not view.value:
                return
            try:
                new_ch = await target.clone(reason=f"Reset by {interaction.user} (via bot)")
                if target.category is not None:
                    try:
                        await new_ch.edit(position=target.position)
                    except Exception:
                        pass
                await target.delete(reason=f"Reset by {interaction.user} (via bot)")
            except Exception:
                pass

        @group.command(name="adult", description="Toggle age-restricted on a channel")
        @app_commands.describe(channel="Channel ID (default: current)")
        async def channel_adult(interaction: discord.Interaction, channel: str = None):
            await interaction.response.defer(ephemeral=True)
            if not self._can(interaction.user) or not self._bot_ok(interaction.guild):
                await interaction.followup.send("❌", ephemeral=True)
                return
            target = self._resolve_channel(interaction, channel)
            if target is None:
                await interaction.followup.send("❌ Invalid channel.", ephemeral=True)
                return
            try:
                new_val = not target.nsfw
                await target.edit(nsfw=new_val, reason=f"Adult toggled by {interaction.user} (via bot)")
                await interaction.followup.send(f"✅ {'on' if new_val else 'off'}", ephemeral=True)
            except Exception:
                await interaction.followup.send("❌", ephemeral=True)

        @group.command(name="mod", description="Grant mod perms on a channel to users/roles")
        @app_commands.describe(channel="Channel ID (default: current)", targets="Space-separated user/role IDs or mentions")
        async def channel_mod(interaction: discord.Interaction, targets: str, channel: str = None):
            await interaction.response.defer(ephemeral=True)
            if not self._can(interaction.user) or not self._bot_ok(interaction.guild):
                await interaction.followup.send("❌", ephemeral=True)
                return
            target = self._resolve_channel(interaction, channel)
            if target is None:
                await interaction.followup.send("❌ Invalid channel.", ephemeral=True)
                return
            users, roles = parse_targets(interaction.guild, targets.split())
            if not users and not roles:
                await interaction.followup.send("❌ No targets.", ephemeral=True)
                return
            ok_any = False
            for t in list(users) + list(roles):
                try:
                    ow = target.overwrites_for(t)
                    ow.manage_messages = True
                    ow.manage_channels = True
                    ow.pin_messages = True
                    ow.manage_permissions = True
                    await target.set_permissions(t, overwrite=ow, reason=f"Mod granted by {interaction.user}")
                    ok_any = True
                except Exception:
                    pass
            await interaction.followup.send("✅" if ok_any else "❌", ephemeral=True)

        tree.add_command(group)

    async def _slash_perm(self, interaction, channel, targets, mode):
        await interaction.response.defer(ephemeral=True)
        if not self._can(interaction.user) or not self._bot_ok(interaction.guild):
            await interaction.followup.send("❌", ephemeral=True)
            return
        target = self._resolve_channel(interaction, channel)
        if target is None:
            await interaction.followup.send("❌ Invalid channel.", ephemeral=True)
            return
        users, roles = parse_targets(interaction.guild, (targets or "").split())
        ok_any = False
        if not users and not roles:
            action_map = {'hide': self.actions.apply_hide, 'show': self.actions.apply_show,
                          'lock': self.actions.apply_lock, 'open': self.actions.apply_open}
            ok_any = await action_map[mode](target, f"{mode} by {interaction.user} (via bot)")
        else:
            for t in list(users) + list(roles):
                if mode == 'hide':
                    ok = await self.actions.apply_hide(target, f"hide by {interaction.user}", target=t)
                elif mode == 'show':
                    ok = await self.actions.apply_show(target, f"show by {interaction.user}", target=t)
                elif mode == 'lock':
                    ok = await self.actions.apply_lock(target, f"lock by {interaction.user}", target=t)
                else:
                    ok = await self.actions.apply_open(target, f"open by {interaction.user}", target=t)
                if ok:
                    ok_any = True
        await interaction.followup.send("✅" if ok_any else "❌", ephemeral=True)

    def _resolve_channel(self, interaction, channel_arg):
        if not channel_arg:
            return interaction.channel if isinstance(interaction.channel, discord.TextChannel) else None
        try:
            cid = int(channel_arg.strip('<#>'))
        except Exception:
            return None
        ch = interaction.guild.get_channel(cid)
        return ch if isinstance(ch, discord.TextChannel) else None

    async def _move_channel(self, channel, offset):
        try:
            if channel.category is not None:
                siblings = [c for c in channel.category.channels if isinstance(c, discord.TextChannel)]
                idx = siblings.index(channel)
                new_idx = max(0, min(len(siblings) - 1, idx + offset))
                new_pos = siblings[new_idx].position
                if offset > 0 and new_idx == len(siblings) - 1:
                    new_pos = siblings[-1].position + 1
                await channel.edit(position=new_pos, reason="Move (via bot)")
            else:
                new_pos = max(0, channel.position + offset)
                await channel.edit(position=new_pos, reason="Move (via bot)")
            return True
        except Exception:
            return False

    async def handle_message(self, message, rest):
        if not self._can(message.author):
            await message.add_reaction('❌')
            return True
        if not self._bot_ok(message.guild):
            await message.add_reaction('❌')
            return True
        tokens = rest.split()
        if not tokens:
            await message.add_reaction('❌')
            return True
        sub = tokens[0].lower()
        args = tokens[1:]

        if sub in ('hide', 'show', 'lock', 'open'):
            target_ch = message.channel
            target_tokens = []
            for tok in args:
                t = tok.strip()
                if re.fullmatch(r'<#\d+>', t) or (t.isdigit() and len(t) >= 15 and message.guild.get_channel(int(t)) is not None and isinstance(message.guild.get_channel(int(t)), discord.TextChannel)):
                    target_ch = message.guild.get_channel(int(t.strip('<#>')))
                else:
                    target_tokens.append(t)
            users, roles = parse_targets(message.guild, target_tokens)
            ok_any = False
            if not users and not roles:
                if sub == 'hide':
                    ok_any = await self.actions.apply_hide(target_ch, f"{sub} by {message.author} (via bot)")
                elif sub == 'show':
                    ok_any = await self.actions.apply_show(target_ch, f"{sub} by {message.author} (via bot)")
                elif sub == 'lock':
                    ok_any = await self.actions.apply_lock(target_ch, f"{sub} by {message.author} (via bot)")
                else:
                    ok_any = await self.actions.apply_open(target_ch, f"{sub} by {message.author} (via bot)")
            else:
                for t in list(users) + list(roles):
                    if sub == 'hide':
                        ok = await self.actions.apply_hide(target_ch, f"{sub} by {message.author}", target=t)
                    elif sub == 'show':
                        ok = await self.actions.apply_show(target_ch, f"{sub} by {message.author}", target=t)
                    elif sub == 'lock':
                        ok = await self.actions.apply_lock(target_ch, f"{sub} by {message.author}", target=t)
                    else:
                        ok = await self.actions.apply_open(target_ch, f"{sub} by {message.author}", target=t)
                    if ok:
                        ok_any = True
            await message.add_reaction('✅' if ok_any else '❌')
            return True

        if sub == 'rename':
            if not args:
                await message.add_reaction('❌')
                return True
            name = " ".join(args)
            try:
                await message.channel.edit(name=name, reason=f"Renamed by {message.author} (via bot)")
                await message.add_reaction('✅')
            except Exception:
                await message.add_reaction('❌')
            return True

        if sub == 'cat':
            if not args:
                await message.add_reaction('❌')
                return True
            cat = None
            if args[0].lower() not in ("none", "0"):
                try:
                    cat = message.guild.get_channel(int(args[0].strip('<#>')))
                except Exception:
                    cat = None
                if cat is None or not isinstance(cat, discord.CategoryChannel):
                    await message.add_reaction('❌')
                    return True
            try:
                await message.channel.edit(category=cat, reason=f"Moved by {message.author} (via bot)")
                await message.add_reaction('✅')
            except Exception:
                await message.add_reaction('❌')
            return True

        if sub == 'move':
            if not args:
                await message.add_reaction('❌')
                return True
            try:
                offset = int(args[0])
            except Exception:
                await message.add_reaction('❌')
                return True
            ok = await self._move_channel(message.channel, offset)
            await message.add_reaction('✅' if ok else '❌')
            return True

        if sub == 'new':
            if not args:
                await message.add_reaction('❌')
                return True
            name = " ".join(args)
            try:
                new_ch = await message.channel.clone(name=name, reason=f"Created by {message.author} (via bot)")
                if message.channel.category is not None:
                    try:
                        await new_ch.edit(position=message.channel.position + 1)
                    except Exception:
                        pass
                await message.channel.send(f"✅ <#{new_ch.id}>")
            except Exception:
                await message.add_reaction('❌')
            return True

        if sub == 'delete':
            view = ConfirmView()
            await message.channel.send(f"Delete <#{message.channel.id}>?", view=view)
            await view.wait()
            if view.value:
                try:
                    await message.channel.delete(reason=f"Deleted by {message.author} (via bot)")
                except Exception:
                    pass
            return True

        if sub == 'reset':
            view = ConfirmView()
            await message.channel.send(f"Reset <#{message.channel.id}>?", view=view)
            await view.wait()
            if not view.value:
                return True
            try:
                new_ch = await message.channel.clone(reason=f"Reset by {message.author} (via bot)")
                if message.channel.category is not None:
                    try:
                        await new_ch.edit(position=message.channel.position)
                    except Exception:
                        pass
                await message.channel.delete(reason=f"Reset by {message.author} (via bot)")
            except Exception:
                pass
            return True

        if sub == 'adult':
            try:
                new_val = not message.channel.nsfw
                await message.channel.edit(nsfw=new_val, reason=f"Adult toggled by {message.author} (via bot)")
                await message.add_reaction('✅')
            except Exception:
                await message.add_reaction('❌')
            return True

        if sub == 'mod':
            if not args:
                await message.add_reaction('❌')
                return True
            users, roles = parse_targets(message.guild, args)
            if not users and not roles:
                await message.add_reaction('❌')
                return True
            ok_any = False
            for t in list(users) + list(roles):
                try:
                    ow = message.channel.overwrites_for(t)
                    ow.manage_messages = True
                    ow.manage_channels = True
                    ow.pin_messages = True
                    ow.manage_permissions = True
                    await message.channel.set_permissions(t, overwrite=ow, reason=f"Mod granted by {message.author}")
                    ok_any = True
                except Exception:
                    pass
            await message.add_reaction('✅' if ok_any else '❌')
            return True

        await message.add_reaction('❌')
        return True

class RoleCommands:
    def __init__(self, tree, actions):
        self.tree = tree
        self.actions = actions
        self._setup_slash()

    def _can(self, member):
        return self.actions.can_manage_roles(member)

    def _bot_ok(self, guild):
        return self.actions.bot_can(guild, 'manage_roles')

    def _setup_slash(self):
        tree = self.tree
        group = app_commands.Group(
            name="role",
            description="Role management commands",
            default_permissions=discord.Permissions(manage_roles=True),
        )

        @group.command(name="list", description="List user IDs with a role")
        @app_commands.describe(role="Role ID or mention", mention="Ping users instead of just IDs")
        async def role_list(interaction: discord.Interaction, role: str, mention: bool = False):
            await interaction.response.defer(ephemeral=True)
            if not self._can(interaction.user):
                await interaction.followup.send("❌", ephemeral=True)
                return
            r = self._resolve_role(interaction.guild, role)
            if r is None:
                await interaction.followup.send("❌ Invalid role.", ephemeral=True)
                return
            members = list(r.members)
            if not members:
                await interaction.followup.send("Empty.", ephemeral=True)
                return
            lines = []
            cur = ""
            for m in members:
                piece = (m.mention if mention else str(m.id)) + "\n"
                if len(cur) + len(piece) > 1900:
                    lines.append(cur)
                    cur = ""
                cur += piece
            if cur:
                lines.append(cur)
            for chunk in lines:
                await interaction.followup.send(chunk, ephemeral=True)

        @group.command(name="listm", description="List users with a role, mentioning them")
        @app_commands.describe(role="Role ID or mention")
        async def role_listm(interaction: discord.Interaction, role: str):
            await interaction.response.defer(ephemeral=True)
            if not self._can(interaction.user):
                await interaction.followup.send("❌", ephemeral=True)
                return
            r = self._resolve_role(interaction.guild, role)
            if r is None:
                await interaction.followup.send("❌ Invalid role.", ephemeral=True)
                return
            members = list(r.members)
            if not members:
                await interaction.followup.send("Empty.", ephemeral=True)
                return
            lines = []
            cur = ""
            for m in members:
                piece = m.mention + "\n"
                if len(cur) + len(piece) > 1900:
                    lines.append(cur)
                    cur = ""
                cur += piece
            if cur:
                lines.append(cur)
            for chunk in lines:
                await interaction.followup.send(chunk, ephemeral=True)

        @group.command(name="create", description="Create a role")
        @app_commands.describe(name="Role name")
        async def role_create(interaction: discord.Interaction, name: str):
            await interaction.response.defer(ephemeral=True)
            if not self._can(interaction.user) or not self._bot_ok(interaction.guild):
                await interaction.followup.send("❌", ephemeral=True)
                return
            try:
                r = await interaction.guild.create_role(name=name, reason=f"Created by {interaction.user}")
                await interaction.followup.send(f"✅ {r.id}", ephemeral=True)
            except Exception:
                await interaction.followup.send("❌", ephemeral=True)

        @group.command(name="delete", description="Delete a role")
        @app_commands.describe(role="Role ID or mention")
        async def role_delete(interaction: discord.Interaction, role: str):
            await interaction.response.defer(ephemeral=True)
            if not self._can(interaction.user) or not self._bot_ok(interaction.guild):
                await interaction.followup.send("❌", ephemeral=True)
                return
            r = self._resolve_role(interaction.guild, role)
            if r is None:
                await interaction.followup.send("❌", ephemeral=True)
                return
            if r.permissions.administrator and not self.actions.is_effective_admin(interaction.user):
                await interaction.followup.send("❌ You can't manage an Administrator role.", ephemeral=True)
                return
            if not self.actions.is_effective_admin(interaction.user):
                if interaction.user.top_role.position <= r.position:
                    await interaction.followup.send("❌ Role not below you.", ephemeral=True)
                    return
            try:
                await r.delete(reason=f"Deleted by {interaction.user}")
                await interaction.followup.send("✅", ephemeral=True)
            except Exception:
                await interaction.followup.send("❌", ephemeral=True)

        @group.command(name="add", description="Add a role to users (comma-separated IDs/mentions after role)")
        @app_commands.describe(role="Role ID or mention", users="Comma-separated user IDs/mentions")
        async def role_add(interaction: discord.Interaction, role: str, users: str):
            await interaction.response.defer(ephemeral=True)
            if not self._can(interaction.user) or not self._bot_ok(interaction.guild):
                await interaction.followup.send("❌", ephemeral=True)
                return
            r = self._resolve_role(interaction.guild, role)
            if r is None:
                await interaction.followup.send("❌ Role invalid.", ephemeral=True)
                return
            if r.permissions.administrator and not self.actions.is_effective_admin(interaction.user):
                await interaction.followup.send("❌ You can't manage an Administrator role.", ephemeral=True)
                return
            if not self.actions.is_effective_admin(interaction.user):
                if interaction.user.top_role.position <= r.position:
                    await interaction.followup.send("❌ Role not below you.", ephemeral=True)
                    return
            targets = self._resolve_members(interaction.guild, users)
            if not targets:
                await interaction.followup.send("❌ No users.", ephemeral=True)
                return
            ok_any = False
            for m in targets:
                if not self.actions.can_act_on(interaction.user, m, interaction.guild):
                    continue
                try:
                    await m.add_roles(r, reason=f"Added by {interaction.user}")
                    ok_any = True
                except Exception:
                    pass
            await interaction.followup.send("✅" if ok_any else "❌", ephemeral=True)

        @group.command(name="rem", description="Remove a role from users")
        @app_commands.describe(role="Role ID or mention", users="Comma-separated user IDs/mentions")
        async def role_rem(interaction: discord.Interaction, role: str, users: str):
            await interaction.response.defer(ephemeral=True)
            if not self._can(interaction.user) or not self._bot_ok(interaction.guild):
                await interaction.followup.send("❌", ephemeral=True)
                return
            r = self._resolve_role(interaction.guild, role)
            if r is None:
                await interaction.followup.send("❌ Role invalid.", ephemeral=True)
                return
            if r.permissions.administrator and not self.actions.is_effective_admin(interaction.user):
                await interaction.followup.send("❌ You can't manage an Administrator role.", ephemeral=True)
                return
            if not self.actions.is_effective_admin(interaction.user):
                if interaction.user.top_role.position <= r.position:
                    await interaction.followup.send("❌ Role not below you.", ephemeral=True)
                    return
            targets = self._resolve_members(interaction.guild, users)
            if not targets:
                await interaction.followup.send("❌ No users.", ephemeral=True)
                return
            ok_any = False
            for m in targets:
                if not self.actions.can_act_on(interaction.user, m, interaction.guild):
                    continue
                try:
                    await m.remove_roles(r, reason=f"Removed by {interaction.user}")
                    ok_any = True
                except Exception:
                    pass
            await interaction.followup.send("✅" if ok_any else "❌", ephemeral=True)

        @group.command(name="color", description="Change a role's color")
        @app_commands.describe(role="Role ID or mention", color="Hex color (# optional)")
        async def role_color(interaction: discord.Interaction, role: str, color: str):
            await interaction.response.defer(ephemeral=True)
            if not self._can(interaction.user) or not self._bot_ok(interaction.guild):
                await interaction.followup.send("❌", ephemeral=True)
                return
            r = self._resolve_role(interaction.guild, role)
            if r is None:
                await interaction.followup.send("❌ Role invalid.", ephemeral=True)
                return
            val = parse_hex_color(color)
            if val is None:
                await interaction.followup.send("❌ Invalid hex.", ephemeral=True)
                return
            if val == 0:
                val = 1
            if r.permissions.administrator and not self.actions.is_effective_admin(interaction.user):
                await interaction.followup.send("❌ You can't manage an Administrator role.", ephemeral=True)
                return
            if not self.actions.is_effective_admin(interaction.user):
                if interaction.user.top_role.position <= r.position:
                    await interaction.followup.send("❌ Role not below you.", ephemeral=True)
                    return
            try:
                await r.edit(color=discord.Color(val), reason=f"Color by {interaction.user}")
                await interaction.followup.send("✅", ephemeral=True)
            except Exception:
                await interaction.followup.send("❌", ephemeral=True)

        @group.command(name="sort", description="Reorder roles: first arg is anchor, following go below in order")
        @app_commands.describe(roles="Space-separated role IDs/mentions (first = anchor)")
        async def role_sort(interaction: discord.Interaction, roles: str):
            await interaction.response.defer(ephemeral=True)
            if not self._can(interaction.user) or not self._bot_ok(interaction.guild):
                await interaction.followup.send("❌", ephemeral=True)
                return
            tokens = roles.split()
            resolved = []
            for tok in tokens:
                r = self._resolve_role(interaction.guild, tok)
                if r is None:
                    await interaction.followup.send(f"❌ Invalid role: {tok}", ephemeral=True)
                    return
                if r.permissions.administrator and not self.actions.is_effective_admin(interaction.user):
                    await interaction.followup.send(f"❌ You can't manage an Administrator role: {r.name}", ephemeral=True)
                    return
                resolved.append(r)
            if not resolved:
                await interaction.followup.send("❌ No roles.", ephemeral=True)
                return
            anchor = resolved[0]
            base = anchor.position
            for i, r in enumerate(resolved):
                try:
                    await r.edit(position=base - i, reason=f"Sort by {interaction.user}")
                except Exception:
                    pass
            await interaction.followup.send("✅", ephemeral=True)

        tree.add_command(group)

    def _resolve_role(self, guild, token):
        if not token:
            return None
        t = token.strip()
        m = re.fullmatch(r'<@&(\d+)>', t)
        if m:
            return guild.get_role(int(m.group(1)))
        if t.isdigit():
            return guild.get_role(int(t))
        return None

    def _resolve_members(self, guild, users_arg):
        out = []
        for tok in users_arg.split(','):
            t = tok.strip()
            if not t:
                continue
            m = re.fullmatch(r'<@!?(\d+)>', t)
            if m:
                mem = guild.get_member(int(m.group(1)))
                if mem:
                    out.append(mem)
                continue
            if t.isdigit():
                mem = guild.get_member(int(t))
                if mem:
                    out.append(mem)
        return out

    async def handle_message(self, message, rest):
        if not self._can(message.author):
            await message.add_reaction('❌')
            return True
        if not self._bot_ok(message.guild):
            await message.add_reaction('❌')
            return True
        tokens = rest.split()
        if not tokens:
            await message.add_reaction('❌')
            return True
        sub = tokens[0].lower()
        args = tokens[1:]

        if sub == 'list':
            if not args:
                await message.add_reaction('❌')
                return True
            r = self._resolve_role(message.guild, args[0])
            if r is None:
                await message.add_reaction('❌')
                return True
            members = list(r.members)
            if not members:
                await message.channel.send("Empty.")
                return True
            lines, cur = [], ""
            for m in members:
                piece = str(m.id) + "\n"
                if len(cur) + len(piece) > 1900:
                    lines.append(cur)
                    cur = ""
                cur += piece
            if cur:
                lines.append(cur)
            for chunk in lines:
                await message.channel.send(chunk)
            return True

        if sub == 'listm':
            if not args:
                await message.add_reaction('❌')
                return True
            r = self._resolve_role(message.guild, args[0])
            if r is None:
                await message.add_reaction('❌')
                return True
            members = list(r.members)
            if not members:
                await message.channel.send("Empty.")
                return True
            lines, cur = [], ""
            for m in members:
                piece = m.mention + "\n"
                if len(cur) + len(piece) > 1900:
                    lines.append(cur)
                    cur = ""
                cur += piece
            if cur:
                lines.append(cur)
            for chunk in lines:
                await message.channel.send(chunk)
            return True

        if sub == 'create':
            if not args:
                await message.add_reaction('❌')
                return True
            name = " ".join(args)
            try:
                r = await message.guild.create_role(name=name, reason=f"Created by {message.author}")
                await message.channel.send(f"✅ {r.id}")
            except Exception:
                await message.add_reaction('❌')
            return True

        if sub == 'delete':
            if not args:
                await message.add_reaction('❌')
                return True
            r = self._resolve_role(message.guild, args[0])
            if r is None:
                await message.add_reaction('❌')
                return True
            if r.permissions.administrator and not self.actions.is_effective_admin(message.author):
                await message.add_reaction('❌')
                return True
            if not self.actions.is_effective_admin(message.author):
                if message.author.top_role.position <= r.position:
                    await message.add_reaction('❌')
                    return True
            try:
                await r.delete(reason=f"Deleted by {message.author}")
                await message.add_reaction('✅')
            except Exception:
                await message.add_reaction('❌')
            return True

        if sub in ('add', 'rem'):
            if len(args) < 2:
                await message.add_reaction('❌')
                return True
            r = self._resolve_role(message.guild, args[0])
            if r is None:
                await message.add_reaction('❌')
                return True
            if r.permissions.administrator and not self.actions.is_effective_admin(message.author):
                await message.add_reaction('❌')
                return True
            if not self.actions.is_effective_admin(message.author):
                if message.author.top_role.position <= r.position:
                    await message.add_reaction('❌')
                    return True
            users_str = " ".join(args[1:])
            targets = self._resolve_members(message.guild, users_str)
            if not targets:
                await message.add_reaction('❌')
                return True
            ok_any = False
            for m in targets:
                if not self.actions.can_act_on(message.author, m, message.guild):
                    continue
                try:
                    if sub == 'add':
                        await m.add_roles(r, reason=f"Added by {message.author}")
                    else:
                        await m.remove_roles(r, reason=f"Removed by {message.author}")
                    ok_any = True
                except Exception:
                    pass
            await message.add_reaction('✅' if ok_any else '❌')
            return True

        if sub == 'color':
            if len(args) < 2:
                await message.add_reaction('❌')
                return True
            r = self._resolve_role(message.guild, args[0])
            if r is None:
                await message.add_reaction('❌')
                return True
            val = parse_hex_color(args[1])
            if val is None:
                await message.add_reaction('❌')
                return True
            if val == 0:
                val = 1
            if r.permissions.administrator and not self.actions.is_effective_admin(message.author):
                await message.add_reaction('❌')
                return True
            if not self.actions.is_effective_admin(message.author):
                if message.author.top_role.position <= r.position:
                    await message.add_reaction('❌')
                    return True
            try:
                await r.edit(color=discord.Color(val), reason=f"Color by {message.author}")
                await message.add_reaction('✅')
            except Exception:
                await message.add_reaction('❌')
            return True

        if sub == 'sort':
            if not args:
                await message.add_reaction('❌')
                return True
            resolved = []
            for tok in args:
                r = self._resolve_role(message.guild, tok)
                if r is None:
                    await message.add_reaction('❌')
                    return True
                if r.permissions.administrator and not self.actions.is_effective_admin(message.author):
                    await message.add_reaction('❌')
                    return True
                resolved.append(r)
            if not resolved:
                await message.add_reaction('❌')
                return True
            base = resolved[0].position
            for i, r in enumerate(resolved):
                try:
                    await r.edit(position=base - i, reason=f"Sort by {message.author}")
                except Exception:
                    pass
            await message.add_reaction('✅')
            return True

        await message.add_reaction('❌')
        return True

class AdminCommands:
    def __init__(self, tree, actions):
        self.tree = tree
        self.actions = actions
        self._setup_slash()

    def _setup_slash(self):
        tree = self.tree

        mod = app_commands.Group(name="mod", description="Moderation commands")

        @mod.command(name="slowmode", description="Set channel slowmode")
        @app_commands.describe(seconds="Slowmode in seconds (0-21600)", channel="Target channel (default: current)")
        @app_commands.default_permissions(manage_channels=True)
        async def mod_slowmode(interaction: discord.Interaction, seconds: int, channel: discord.TextChannel = None):
            await interaction.response.defer(ephemeral=True)
            if not self.actions.can_manage_channels(interaction.user):
                await interaction.followup.send("❌ You don't have permission.", ephemeral=True)
                return
            target = channel or interaction.channel
            if not self.actions.bot_can(interaction.guild, 'manage_channels'):
                await interaction.followup.send("❌ I don't have permission.", ephemeral=True)
                return
            if seconds < 0 or seconds > 21600:
                await interaction.followup.send("❌ Time must be between 0 and 21600 seconds.", ephemeral=True)
                return
            reason = f"Slowmode set by {interaction.user} (via bot)"
            ok = await self.actions.apply_slowmode(target, seconds, reason)
            await interaction.followup.send("✅" if ok else "❌", ephemeral=True)

        @mod.command(name="purge", description="Delete the last N messages")
        @app_commands.describe(amount="Number of messages (1-100)")
        @app_commands.default_permissions(manage_messages=True)
        async def mod_purge(interaction: discord.Interaction, amount: int):
            await interaction.response.defer(ephemeral=True)
            if not self.actions.can_manage_messages(interaction.user):
                await interaction.followup.send("❌ You don't have permission.", ephemeral=True)
                return
            if not self.actions.bot_can(interaction.guild, 'manage_messages'):
                await interaction.followup.send("❌ I don't have permission.", ephemeral=True)
                return
            if amount < 1 or amount > 100:
                await interaction.followup.send("❌ Amount must be between 1 and 100.", ephemeral=True)
                return
            buffer = []
            remaining = amount
            before = None
            while remaining > 0:
                kwargs = {'limit': 100}
                if before is not None:
                    kwargs['before'] = before
                batch = [m async for m in interaction.channel.history(**kwargs)]
                if not batch:
                    break
                await asyncio.sleep(2)
                for m in batch:
                    if m.pinned:
                        continue
                    buffer.append(m.id)
                    remaining -= 1
                    if len(buffer) >= 100:
                        await self.actions.delete_block(interaction.channel, buffer)
                        buffer = []
                    if remaining <= 0:
                        break
                before = batch[-1]
            if buffer:
                await self.actions.delete_block(interaction.channel, buffer)
            await interaction.followup.send("✅", ephemeral=True)

        @mod.command(name="purges", description="Delete messages matching a term from history")
        @app_commands.describe(count="Max messages to delete", term="Text to match (case-insensitive)")
        @app_commands.default_permissions(manage_messages=True)
        async def mod_purges(interaction: discord.Interaction, count: int, term: str):
            await interaction.response.defer(ephemeral=True)
            if not self.actions.can_manage_messages(interaction.user):
                await interaction.followup.send("❌ You don't have permission.", ephemeral=True)
                return
            if not self.actions.bot_can(interaction.guild, 'manage_messages'):
                await interaction.followup.send("❌ I don't have permission.", ephemeral=True)
                return
            if count < 1 or count > 1000:
                await interaction.followup.send("❌ count must be 1-1000.", ephemeral=True)
                return
            term_low = term.lower()
            buffer = []
            remaining = count
            total_deleted = total_failed = 0
            before = None
            while remaining > 0:
                kwargs = {'limit': 100}
                if before is not None:
                    kwargs['before'] = before
                batch = [m async for m in interaction.channel.history(**kwargs)]
                if not batch:
                    break
                await asyncio.sleep(2)
                for m in batch:
                    if m.pinned:
                        continue
                    if term_low in (m.content or '').lower():
                        buffer.append(m.id)
                        remaining -= 1
                        if len(buffer) >= 100:
                            d, f = await self.actions.delete_block(interaction.channel, buffer)
                            total_deleted += d
                            total_failed += f
                            buffer = []
                        if remaining <= 0:
                            break
                before = batch[-1]
            if buffer:
                d, f = await self.actions.delete_block(interaction.channel, buffer)
                total_deleted += d
                total_failed += f
            await interaction.followup.send(
                f"✅ Deleted {total_deleted}" + (f" · ❌ {total_failed} failed" if total_failed else ""),
                ephemeral=True,
            )

        @mod.command(name="pin", description="Pin or unpin the given message ID")
        @app_commands.describe(message_id="Message ID")
        @app_commands.default_permissions(manage_messages=True)
        async def mod_pin(interaction: discord.Interaction, message_id: str):
            await interaction.response.defer(ephemeral=True)
            if not self.actions.can_manage_messages(interaction.user):
                await interaction.followup.send("❌ You don't have permission.", ephemeral=True)
                return
            if not self.actions.bot_can(interaction.guild, 'manage_messages'):
                await interaction.followup.send("❌ I don't have permission.", ephemeral=True)
                return
            try:
                msg = await interaction.channel.fetch_message(int(message_id))
                if msg.pinned:
                    await msg.unpin(reason=f"Unpinned by {interaction.user} (via bot)")
                else:
                    await msg.pin(reason=f"Pinned by {interaction.user} (via bot)")
                await interaction.followup.send("✅", ephemeral=True)
            except Exception:
                await interaction.followup.send("❌", ephemeral=True)

        @mod.command(name="kick", description="Kick a member or all members with a role")
        @app_commands.describe(member="Member to kick", role="Role: kick all members with this role", reason="Reason")
        @app_commands.default_permissions(kick_members=True)
        async def mod_kick(interaction: discord.Interaction, member: discord.Member = None, role: discord.Role = None, reason: str = None):
            await interaction.response.defer(ephemeral=True)
            if not self.actions.can_moderate(interaction.user, 'kick_members'):
                await interaction.followup.send("❌ You don't have permission.", ephemeral=True)
                return
            if not self.actions.bot_can(interaction.guild, 'kick_members'):
                await interaction.followup.send("❌ I don't have permission.", ephemeral=True)
                return
            targets = []
            if role is not None:
                targets = [m for m in role.members]
            elif member is not None:
                targets = [member]
            if not targets:
                await interaction.followup.send("❌ No targets.", ephemeral=True)
                return
            ok_any = False
            for t in targets:
                if not self.actions.can_act_on(interaction.user, t, interaction.guild):
                    continue
                ok = await self.actions.apply_kick(t, reason or f"Kicked by {interaction.user} (via bot)")
                if ok:
                    ok_any = True
            await interaction.followup.send("✅" if ok_any else "❌", ephemeral=True)

        @mod.command(name="ban", description="Ban a member or all members with a role")
        @app_commands.describe(member="Member to ban", role="Role: ban all members with this role", reason="Reason")
        @app_commands.default_permissions(ban_members=True)
        async def mod_ban(interaction: discord.Interaction, member: discord.Member = None, role: discord.Role = None, reason: str = None):
            await interaction.response.defer(ephemeral=True)
            if not self.actions.can_moderate(interaction.user, 'ban_members'):
                await interaction.followup.send("❌ You don't have permission.", ephemeral=True)
                return
            if not self.actions.bot_can(interaction.guild, 'ban_members'):
                await interaction.followup.send("❌ I don't have permission.", ephemeral=True)
                return
            targets = []
            if role is not None:
                targets = [m for m in role.members]
            elif member is not None:
                targets = [member]
            if not targets:
                await interaction.followup.send("❌ No targets.", ephemeral=True)
                return
            ok_any = False
            for t in targets:
                if not self.actions.can_act_on(interaction.user, t, interaction.guild):
                    continue
                ok = await self.actions.apply_ban(t, reason or f"Banned by {interaction.user} (via bot)")
                if ok:
                    ok_any = True
            await interaction.followup.send("✅" if ok_any else "❌", ephemeral=True)

        @mod.command(name="mute", description="Timeout a member")
        @app_commands.describe(member="Member to mute", duration="e.g. 10m, 1h, 1d", reason="Reason")
        @app_commands.default_permissions(moderate_members=True)
        async def mod_mute(interaction: discord.Interaction, member: discord.Member, duration: str, reason: str = None):
            await interaction.response.defer(ephemeral=True)
            if not self.actions.can_moderate(interaction.user, 'moderate_members'):
                await interaction.followup.send("❌ You don't have permission.", ephemeral=True)
                return
            if not self.actions.bot_can(interaction.guild, 'moderate_members'):
                await interaction.followup.send("❌ I don't have permission.", ephemeral=True)
                return
            d = self.actions.parse_duration(duration)
            if d is None:
                await interaction.followup.send("❌ Invalid duration.", ephemeral=True)
                return
            if not self.actions.can_act_on(interaction.user, member, interaction.guild):
                await interaction.followup.send("❌ Can't act on that member.", ephemeral=True)
                return
            ok = await self.actions.apply_mute(member, d, reason or f"Muted by {interaction.user} (via bot)")
            await interaction.followup.send("✅" if ok else "❌", ephemeral=True)

        @mod.command(name="unmute", description="Remove timeout from a member")
        @app_commands.describe(member="Member to unmute")
        @app_commands.default_permissions(moderate_members=True)
        async def mod_unmute(interaction: discord.Interaction, member: discord.Member):
            await interaction.response.defer(ephemeral=True)
            if not self.actions.can_moderate(interaction.user, 'moderate_members'):
                await interaction.followup.send("❌ You don't have permission.", ephemeral=True)
                return
            if not self.actions.bot_can(interaction.guild, 'moderate_members'):
                await interaction.followup.send("❌ I don't have permission.", ephemeral=True)
                return
            ok = await self.actions.apply_unmute(member, reason=f"Unmuted by {interaction.user} (via bot)")
            await interaction.followup.send("✅" if ok else "❌", ephemeral=True)

        @mod.command(name="unban", description="Unban a user")
        @app_commands.describe(user_id="User ID to unban", reason="Reason")
        @app_commands.default_permissions(ban_members=True)
        async def mod_unban(interaction: discord.Interaction, user_id: str, reason: str = None):
            await interaction.response.defer(ephemeral=True)
            if not self.actions.can_moderate(interaction.user, 'ban_members'):
                await interaction.followup.send("❌ You don't have permission.", ephemeral=True)
                return
            if not self.actions.bot_can(interaction.guild, 'ban_members'):
                await interaction.followup.send("❌ I don't have permission.", ephemeral=True)
                return
            if not user_id.isdigit():
                await interaction.followup.send("❌ Invalid user ID.", ephemeral=True)
                return
            ok = await self.actions.apply_unban(interaction.guild, int(user_id), reason or f"Unbanned by {interaction.user} (via bot)")
            await interaction.followup.send("✅" if ok else "❌", ephemeral=True)

        @mod.command(name="nick", description="Change a member's nickname")
        @app_commands.describe(member="Member (default: yourself)", nickname="New nickname")
        @app_commands.default_permissions(manage_nicknames=True)
        async def mod_nick(interaction: discord.Interaction, nickname: str, member: discord.Member = None):
            await interaction.response.defer(ephemeral=True)
            target = member or interaction.user
            if target.id != interaction.user.id:
                if not self.actions.can_manage_nicknames(interaction.user):
                    await interaction.followup.send("❌ You don't have permission.", ephemeral=True)
                    return
                if not self.actions.can_act_on(interaction.user, target, interaction.guild):
                    await interaction.followup.send("❌ Can't act on that member.", ephemeral=True)
                    return
            if not self.actions.bot_can(interaction.guild, 'manage_nicknames'):
                await interaction.followup.send("❌ I don't have permission.", ephemeral=True)
                return
            try:
                await target.edit(nick=nickname, reason=f"Nick changed by {interaction.user} (via bot)")
                await interaction.followup.send("✅", ephemeral=True)
            except discord.Forbidden as e:
                print(f"NICK FORBIDDEN: {e}")
                await interaction.followup.send("❌", ephemeral=True)
            except Exception as e:
                print(f"NICK ERROR: {e}")
                await interaction.followup.send("❌", ephemeral=True)

        @mod.command(name="userinfo", description="Show user info")
        @app_commands.describe(user="User (default: yourself)")
        async def mod_userinfo(interaction: discord.Interaction, user: discord.User = None):
            await interaction.response.defer(ephemeral=True)
            target = user or interaction.user
            try:
                await self._send_userinfo(interaction.channel, target)
            except Exception:
                await interaction.followup.send("❌", ephemeral=True)

        tree.add_command(mod)

        bl = app_commands.Group(
            name="blacklist",
            description="Manage the blacklist",
            default_permissions=discord.Permissions(manage_messages=True),
        )

        @bl.command(name="list", description="List blacklist entries")
        async def bl_list(interaction: discord.Interaction):
            await interaction.response.defer(ephemeral=True)
            if not self.actions.can_manage_messages(interaction.user):
                await interaction.followup.send("❌ You don't have permission.", ephemeral=True)
                return
            entries = sorted(self.actions.blacklist.items())
            view = BlacklistView(entries)
            view.update_buttons()
            await interaction.followup.send(embed=view.build_embed(), view=view if entries else None, ephemeral=True)

        @bl.command(name="add", description="Add a word to the blacklist")
        @app_commands.describe(word="Word to blacklist", level="low / high / mute / kick / ban")
        async def bl_add(interaction: discord.Interaction, word: str, level: str = "low"):
            await interaction.response.defer(ephemeral=True)
            if not self.actions.can_manage_messages(interaction.user):
                await interaction.followup.send("❌ You don't have permission.", ephemeral=True)
                return
            lvl = level.lower()
            if lvl not in BLACKLIST_LEVELS:
                await interaction.followup.send("❌ Invalid level.", ephemeral=True)
                return
            if not self.actions.can_set_level(interaction.user, lvl):
                await interaction.followup.send("❌ You can't set that level.", ephemeral=True)
                return
            self.actions.blacklist[word.lower()] = lvl
            self.actions._save_blacklist()
            await interaction.followup.send(f"✅ `{word.lower()}` → **{lvl}**", ephemeral=True)

        @bl.command(name="remove", description="Remove a word from the blacklist")
        @app_commands.describe(word="Word to remove")
        async def bl_remove(interaction: discord.Interaction, word: str):
            await interaction.response.defer(ephemeral=True)
            if not self.actions.can_manage_messages(interaction.user):
                await interaction.followup.send("❌ You don't have permission.", ephemeral=True)
                return
            if word.lower() in self.actions.blacklist:
                del self.actions.blacklist[word.lower()]
                self.actions._save_blacklist()
                await interaction.followup.send(f"✅ Removed `{word.lower()}`", ephemeral=True)
            else:
                await interaction.followup.send("❌ Not found.", ephemeral=True)

        tree.add_command(bl)

        @tree.command(name="sendemb", description="Send or edit an embed message as the bot")
        @app_commands.describe(
            color="Hex color (000000-FFFFFF, optional #)",
            channel="Target channel ID (default: current)",
            role_text="Button labels, use \"\" for spaces",
            role_id="Space-separated role IDs matching role_text",
            button_style="primary / secondary / success / danger",
            button_emoji="Emoji for role buttons (optional)",
            button_type="addrem / add / rem / select",
            pic_url="Image URL (optional)",
            pic_pos="thumbnail or image (default: thumbnail)",
            edit="Message ID or link to edit",
            text_only="Edit only the text, keep existing buttons",
        )
        @app_commands.default_permissions(manage_channels=True)
        @app_commands.choices(button_style=[
            app_commands.Choice(name="primary", value="primary"),
            app_commands.Choice(name="secondary", value="secondary"),
            app_commands.Choice(name="success", value="success"),
            app_commands.Choice(name="danger", value="danger"),
        ])
        @app_commands.choices(button_type=[
            app_commands.Choice(name="addrem", value="addrem"),
            app_commands.Choice(name="add", value="add"),
            app_commands.Choice(name="rem", value="rem"),
            app_commands.Choice(name="select", value="select"),
        ])
        async def slash_sendemb(
            interaction: discord.Interaction,
            color: str = "5865F2",
            channel: str = None,
            role_text: str = None,
            role_id: str = None,
            button_style: app_commands.Choice[str] = None,
            button_emoji: str = None,
            button_type: app_commands.Choice[str] = None,
            pic_url: str = None,
            pic_pos: str = None,
            edit: str = None,
            text_only: bool = False,
        ):
            if not self.actions.can_manage_channels(interaction.user):
                await interaction.response.send_message("❌ You don't have permission.", ephemeral=True)
                return
            parsed_color = parse_hex_color(color)
            if parsed_color is None:
                await interaction.response.send_message("❌ Invalid color. Use 000000-FFFFFF.", ephemeral=True)
                return
            edit_target = None
            if edit:
                edit_target = await self._resolve_edit_target(interaction, edit)
                if edit_target is None:
                    await interaction.response.send_message("❌ Could not find message to edit.", ephemeral=True)
                    return
                if edit_target.author.id != self.actions.bot.user.id:
                    await interaction.response.send_message("❌ I can only edit my own messages.", ephemeral=True)
                    return
            target = interaction.channel
            if channel:
                try:
                    target = interaction.guild.get_channel(int(channel.strip()))
                except Exception:
                    target = None
                if target is None or not isinstance(target, discord.TextChannel):
                    await interaction.response.send_message("❌ Invalid channel ID.", ephemeral=True)
                    return
            style_value = button_style.value if button_style else "primary"
            type_value = button_type.value if button_type else "addrem"
            emoji_value = button_emoji.strip() if button_emoji else None
            pos = (pic_pos or "thumbnail").strip().lower()
            if pos not in ("thumbnail", "image"):
                await interaction.response.send_message("❌ pic_pos must be 'thumbnail' or 'image'.", ephemeral=True)
                return
            role_labels = []
            if (role_text or role_id) and not text_only:
                texts = split_quoted(role_text) if role_text else []
                ids = role_id.split() if role_id else []
                if len(texts) != len(ids):
                    await interaction.response.send_message("❌ role_text and role_id must have the same number of items.", ephemeral=True)
                    return
                if len(texts) > 25:
                    await interaction.response.send_message("❌ Maximum 25 roles.", ephemeral=True)
                    return
                if not self.actions.can_manage_roles(interaction.user):
                    await interaction.response.send_message("❌ You need Manage Roles to add role buttons.", ephemeral=True)
                    return
                if not self.actions.bot_can(interaction.guild, 'manage_roles'):
                    await interaction.response.send_message("❌ I need Manage Roles to add role buttons.", ephemeral=True)
                    return
                me = interaction.guild.me
                for rid, label in zip(ids, texts):
                    if not rid.isdigit():
                        await interaction.response.send_message(f"❌ Invalid role ID: {rid}", ephemeral=True)
                        return
                    role = interaction.guild.get_role(int(rid))
                    if role is None:
                        await interaction.response.send_message(f"❌ Role not found: {rid}", ephemeral=True)
                        return
                    if role.permissions.administrator and not self.actions.is_effective_admin(interaction.user):
                        await interaction.response.send_message("❌ You can't manage an Administrator role.", ephemeral=True)
                        return
                    if not self.actions.is_effective_admin(interaction.user):
                        if interaction.user.top_role.position <= role.position:
                            await interaction.response.send_message(f"❌ Role {role.name} is not below your highest role.", ephemeral=True)
                            return
                    if me is None or me.top_role.position <= role.position:
                        await interaction.response.send_message(f"❌ Role {role.name} is above my highest role.", ephemeral=True)
                        return
                    if role.managed:
                        await interaction.response.send_message(f"❌ Role {role.name} is managed by an integration.", ephemeral=True)
                        return
                    role_labels.append((role, label))
            modal = SendEmbModal(parsed_color, target, role_labels, style_value, emoji_value, pic_url, pos, edit_target, text_only, type_value)
            await interaction.response.send_modal(modal)
        
        @tree.command(name="sendmsg", description="Send a plain message with text, files, links")
        @app_commands.describe(
            channel="Target channel ID (default: current)",
            text="Message text",
            files="Attachments",
            links="Space-separated URLs (images/videos/docs)",
            anon="Hide your name (requires Manage Messages, Admin or Owner)",
        )
        async def slash_sendmsg(
            interaction: discord.Interaction,
            channel: str = None,
            text: str = None,
            files: discord.Attachment = None,
            links: str = None,
            anon: bool = False,
        ):
            await interaction.response.defer(ephemeral=True)
            target = interaction.channel
            if channel:
                try:
                    target = interaction.guild.get_channel(int(channel.strip()))
                except Exception:
                    target = None
                if target is None or not isinstance(target, discord.TextChannel):
                    await interaction.followup.send("❌ Invalid channel ID.", ephemeral=True)
                    return
            can_anon = self.actions.can_manage_messages(interaction.user)
            use_anon = bool(anon) and can_anon
            content = text or ""
            file_list = []
            if files is not None:
                file_list.append(await files.to_file())
            if links:
                content = (content + "\n" + links).strip()
            if not content and not file_list:
                await interaction.followup.send("❌ Nothing to send.", ephemeral=True)
                return
            if not use_anon:
                content = (content + f"\nSended by {interaction.user.mention}").strip()
            try:
                await target.send(content=content or None, files=file_list)
            except Exception:
                await interaction.followup.send("❌ Could not send message.", ephemeral=True)
                return
            await interaction.followup.send("✅", ephemeral=True)

        @tree.command(name="cloneset", description="Copy overwrites from a channel to the current one, or from current channel to its category")
        @app_commands.describe(source="Source channel ID, or 'category'/'cat' to copy current channel's overwrites to its category")
        @app_commands.default_permissions(manage_channels=True)
        async def slash_cloneset(interaction: discord.Interaction, source: str):
            await interaction.response.defer(ephemeral=True)
            if not self.actions.can_manage_channels(interaction.user):
                await interaction.followup.send("❌ You don't have permission.", ephemeral=True)
                return
            if not self.actions.bot_can(interaction.guild, 'manage_channels'):
                await interaction.followup.send("❌ I don't have permission.", ephemeral=True)
                return
            reason = f"Cloneset by {interaction.user} (via bot)"
            src_low = (source or "").strip().lower()
            if src_low in ("category", "cat"):
                current = interaction.channel
                if not isinstance(current, discord.TextChannel) or current.category is None:
                    await interaction.followup.send("❌ Current channel has no category.", ephemeral=True)
                    return
                ok = await self.actions.apply_clone_category(current, current.category, reason)
                await interaction.followup.send("✅" if ok else "❌", ephemeral=True)
                return
            try:
                src = interaction.guild.get_channel(int(source))
            except Exception:
                src = None
            if src is None or not isinstance(src, discord.TextChannel):
                await interaction.followup.send("❌ Invalid source channel.", ephemeral=True)
                return
            ok = await self.actions.apply_clone(src, interaction.channel, reason)
            await interaction.followup.send("✅" if ok else "❌", ephemeral=True)

        @tree.command(name="invite", description="Create an invite")
        @app_commands.describe(expire="e.g. 1d, 2h30m, or 0 for never", uses="Max uses, 0 = infinite", temporary="Temporary invite", role="Role to grant on join")
        @app_commands.default_permissions(create_instant_invite=True)
        async def slash_invite(interaction: discord.Interaction, expire: str = None, uses: int = None, temporary: bool = None, role: discord.Role = None):
            await interaction.response.defer(ephemeral=True)
            if not self.actions.can_create_invite(interaction.user):
                await interaction.followup.send("❌ You don't have permission.", ephemeral=True)
                return
            if not self.actions.bot_can(interaction.guild, 'create_instant_invite'):
                await interaction.followup.send("❌ I don't have permission.", ephemeral=True)
                return
            max_age = 86400
            if expire is not None:
                if expire == '0':
                    max_age = 0
                else:
                    d = self.actions.parse_duration(expire)
                    if d is None:
                        await interaction.followup.send("❌ Invalid expire.", ephemeral=True)
                        return
                    max_age = int(d.total_seconds())
            max_uses = 0 if uses is None else max(0, int(uses))
            temp_flag = bool(temporary) if temporary is not None else False
            roles = [role] if role is not None else []
            if roles:
                if not self.actions.is_effective_admin(interaction.user):
                    if interaction.user.top_role.position <= role.position:
                        await interaction.followup.send("❌ Role is not below your highest role.", ephemeral=True)
                        return
            payload = {
                'max_age': max_age,
                'max_uses': max_uses,
                'temporary': temp_flag,
                'unique': False,
                'reason': f"Invite created by {interaction.user} (via bot)",
            }
            if roles:
                payload['role_ids'] = [str(r.id) for r in roles]
            url = f"https://discord.com/api/v10/channels/{interaction.channel.id}/invites"
            headers = {
                'Authorization': f"Bot {self.actions.bot.http.token}",
                'Content-Type': 'application/json',
            }
            try:
                async with aiohttp.ClientSession() as session:
                    async with session.post(url, headers=headers, json=payload) as resp:
                        if resp.status in (200, 201):
                            data = await resp.json()
                            code = data.get('code')
                            if code:
                                await interaction.followup.send(f"https://discord.gg/{code}", ephemeral=True)
                            else:
                                await interaction.followup.send("❌", ephemeral=True)
                        else:
                            await interaction.followup.send("❌", ephemeral=True)
            except Exception:
                await interaction.followup.send("❌", ephemeral=True)

    async def _send_userinfo(self, channel, user):
        if isinstance(user, discord.Object):
            fetched = await self.actions.bot.fetch_user(user.id)
            member = channel.guild.get_member(user.id) if channel.guild else None
        else:
            fetched = user
            member = user if isinstance(user, discord.Member) else (channel.guild.get_member(user.id) if channel.guild else None)
        color = self.actions.highest_role_color(member)
        embed = discord.Embed(title=f"User info: {fetched.name}", color=color)
        embed.set_thumbnail(url=fetched.display_avatar.url if fetched.display_avatar else None)
        embed.add_field(name="Global name", value=fetched.global_name or "None", inline=True)
        embed.add_field(name="Username", value=fetched.name, inline=True)
        if member is not None:
            embed.add_field(name="Guild nickname", value=member.nick or "None", inline=True)
            embed.add_field(name="Member type", value=self.actions.member_type(channel.guild, member), inline=True)
        else:
            embed.add_field(name="Guild nickname", value="None", inline=True)
            embed.add_field(name="Member type", value="None", inline=True)
        embed.add_field(name="Account created", value=discord.utils.format_dt(fetched.created_at, style="R"), inline=True)
        if member is not None and member.joined_at is not None:
            embed.add_field(name="Joined server", value=discord.utils.format_dt(member.joined_at, style="R"), inline=True)
        else:
            embed.add_field(name="Joined server", value="None", inline=True)
        embed.add_field(name="User ID", value=str(fetched.id), inline=False)
        await channel.send(embed=embed)

    async def _resolve_edit_target(self, interaction, target_ref):
        if not target_ref:
            return None
        link = extract_message_link(target_ref)
        if link is not None:
            guild_id, channel_id, message_id = link
            if interaction.guild is None or guild_id != interaction.guild.id:
                return None
            channel = interaction.guild.get_channel(channel_id)
            if channel is None or not isinstance(channel, discord.TextChannel):
                return None
            try:
                return await channel.fetch_message(message_id)
            except Exception:
                return None
        if target_ref.isdigit():
            try:
                return await interaction.channel.fetch_message(int(target_ref))
            except Exception:
                return None
        return None

    async def handle_message(self, message):
        if message.author.id == self.actions.bot.user.id:
            return False
        if not message.content:
            return False
        stripped = message.content.strip()
        if not stripped.startswith('!'):
            return False
        normalized = normalize(stripped)
        if not normalized:
            return False
        if message.guild is None:
            return False
        bl_level = self.actions.check_blacklist(message)
        if bl_level is not None:
            await self.actions.apply_blacklist_action(message, bl_level)
        if normalized.startswith('blacklist'):
            if not self.actions.can_manage_messages(message.author):
                await message.add_reaction('❌')
                return True
            rest = normalized[len('blacklist'):].strip()
            if not rest:
                entries = sorted(self.actions.blacklist.items())
                view = BlacklistView(entries)
                await view.send_to(message.channel)
                return True
            parts = rest.split()
            sub = parts[0].lower()
            if sub == 'add':
                if len(parts) < 2:
                    await message.add_reaction('❌')
                    return True
                word = parts[1].lower()
                level = parts[2].lower() if len(parts) >= 3 else 'low'
                if level not in BLACKLIST_LEVELS:
                    await message.add_reaction('❌')
                    return True
                if not self.actions.can_set_level(message.author, level):
                    await message.add_reaction('❌')
                    return True
                self.actions.blacklist[word] = level
                self.actions._save_blacklist()
                await message.add_reaction('✅')
                return True
            if sub in ('rem', 'remove', 'del', 'delete'):
                if len(parts) < 2:
                    await message.add_reaction('❌')
                    return True
                word = parts[1].lower()
                if word in self.actions.blacklist:
                    del self.actions.blacklist[word]
                    self.actions._save_blacklist()
                    await message.add_reaction('✅')
                else:
                    await message.add_reaction('❌')
                return True
            await message.add_reaction('❌')
            return True
        if normalized.startswith('userinfo'):
            user = self._resolve_user(message)
            try:
                await self._send_userinfo(message.channel, user)
            except Exception:
                await message.add_reaction('❌')
            return True
        if normalized.startswith('invite'):
            rest = normalized[len('invite'):].strip()
            if rest in ('help', '?', '-h', '--help'):
                await message.channel.send(embed=self._invite_help_embed())
                return True
            return await self._send_invite(message, rest)
        if normalized.startswith('nick'):
            rest = stripped[stripped.lower().index('nick') + 4:].strip()
            return await self._handle_nick(message, rest)
        if normalized.startswith('slowmode'):
            rest = normalized[len('slowmode'):].strip()
            if not rest or not rest.isdigit():
                await message.add_reaction('❌')
                return True
            if not self.actions.can_manage_channels(message.author):
                await message.add_reaction('❌')
                return True
            if not self.actions.bot_can(message.guild, 'manage_channels'):
                await message.add_reaction('❌')
                return True
            seconds = int(rest)
            if seconds < 0 or seconds > 21600:
                await message.add_reaction('❌')
                return True
            reason = f"Slowmode set by {message.author} (via bot)"
            ok = await self.actions.apply_slowmode(message.channel, seconds, reason)
            await message.add_reaction('✅' if ok else '❌')
            return True
        if normalized.startswith('cloneset'):
            if not self.actions.can_manage_channels(message.author):
                await message.add_reaction('❌')
                return True
            if not self.actions.bot_can(message.guild, 'manage_channels'):
                await message.add_reaction('❌')
                return True
            rest = normalized[len('cloneset'):].strip()
            reason = f"Cloneset by {message.author} (via bot)"
            if rest in ("category", "cat"):
                current = message.channel
                if not isinstance(current, discord.TextChannel) or current.category is None:
                    await message.add_reaction('❌')
                    return True
                ok = await self.actions.apply_clone_category(current, current.category, reason)
                await message.add_reaction('✅' if ok else '❌')
                return True
            ids = self._extract_ids(rest)
            if len(ids) != 1:
                await message.add_reaction('❌')
                return True
            source = message.guild.get_channel(ids[0])
            if source is None or not isinstance(source, discord.TextChannel):
                await message.add_reaction('❌')
                return True
            ok = await self.actions.apply_clone(source, message.channel, reason)
            await message.add_reaction('✅' if ok else '❌')
            return True
        if normalized.startswith('purge'):
            if not self.actions.can_manage_messages(message.author):
                await message.add_reaction('❌')
                return True
            if not self.actions.bot_can(message.guild, 'manage_messages'):
                await message.add_reaction('❌')
                return True
            rest = normalized[len('purge'):].strip()
            try:
                if message.reference is not None:
                    target_id = message.reference.message_id
                    buffer = []
                    before = None
                    while True:
                        kwargs = {'limit': 100}
                        if before is not None:
                            kwargs['before'] = before
                        batch = [m async for m in message.channel.history(**kwargs)]
                        if not batch:
                            break
                        await asyncio.sleep(2)
                        stop = False
                        for m in batch:
                            if m.id == target_id:
                                stop = True
                                break
                            if not m.pinned and m.id != message.id:
                                buffer.append(m.id)
                                if len(buffer) >= 100:
                                    await self.actions.delete_block(message.channel, buffer)
                                    buffer = []
                        if stop:
                            break
                        before = batch[-1]
                    if target_id not in buffer:
                        buffer.append(target_id)
                    buffer.append(message.id)
                    if buffer:
                        await self.actions.delete_block(message.channel, buffer)
                    return True
                else:
                    if not rest.isdigit():
                        await message.add_reaction('❌')
                        return True
                    n = int(rest)
                    if n < 1:
                        await message.add_reaction('❌')
                        return True
                    buffer = []
                    remaining = n
                    before = None
                    while remaining > 0:
                        kwargs = {'limit': 100}
                        if before is not None:
                            kwargs['before'] = before
                        batch = [m async for m in message.channel.history(**kwargs)]
                        if not batch:
                            break
                        await asyncio.sleep(2)
                        for m in batch:
                            if m.id == message.id or m.pinned:
                                continue
                            buffer.append(m.id)
                            remaining -= 1
                            if len(buffer) >= 100:
                                await self.actions.delete_block(message.channel, buffer)
                                buffer = []
                            if remaining <= 0:
                                break
                        before = batch[-1]
                    if buffer:
                        await self.actions.delete_block(message.channel, buffer)
                    return True
            except Exception:
                try:
                    await message.channel.send("❌", delete_after=3)
                except Exception:
                    pass
                return True
        if normalized.startswith('pin'):
            if not self.actions.can_manage_messages(message.author):
                await message.add_reaction('❌')
                return True
            if not self.actions.bot_can(message.guild, 'manage_messages'):
                await message.add_reaction('❌')
                return True
            if message.reference is None:
                await message.add_reaction('❌')
                return True
            try:
                target = await message.channel.fetch_message(message.reference.message_id)
                reason = f"Pin toggled by {message.author} (via bot)"
                if target.pinned:
                    await target.unpin(reason=reason)
                else:
                    await target.pin(reason=reason)
                await message.add_reaction('✅')
            except Exception:
                await message.add_reaction('❌')
            return True
        if normalized.startswith('kick'):
            if not self.actions.can_moderate(message.author, 'kick_members'):
                await message.add_reaction('❌')
                return True
            if not self.actions.bot_can(message.guild, 'kick_members'):
                await message.add_reaction('❌')
                return True
            targets = self._resolve_targets(message)
            if not targets:
                await message.add_reaction('❌')
                return True
            ok_any = False
            for t in targets:
                if not self.actions.can_act_on(message.author, t, message.guild):
                    continue
                ok = await self.actions.apply_kick(t, f"Kicked by {message.author} (via bot)")
                if ok:
                    ok_any = True
            await message.add_reaction('✅' if ok_any else '❌')
            return True
        if normalized.startswith('ban') and not normalized.startswith('banner'):
            if not self.actions.can_moderate(message.author, 'ban_members'):
                await message.add_reaction('❌')
                return True
            if not self.actions.bot_can(message.guild, 'ban_members'):
                await message.add_reaction('❌')
                return True
            targets = self._resolve_targets(message)
            if not targets:
                await message.add_reaction('❌')
                return True
            ok_any = False
            for t in targets:
                if not self.actions.can_act_on(message.author, t, message.guild):
                    continue
                ok = await self.actions.apply_ban(t, f"Banned by {message.author} (via bot)")
                if ok:
                    ok_any = True
            await message.add_reaction('✅' if ok_any else '❌')
            return True
        if normalized.startswith('mute'):
            if not self.actions.can_moderate(message.author, 'moderate_members'):
                await message.add_reaction('❌')
                return True
            if not self.actions.bot_can(message.guild, 'moderate_members'):
                await message.add_reaction('❌')
                return True
            rest = normalized[len('mute'):].strip()
            tokens = rest.split()
            duration = None
            for tok in tokens:
                d = self.actions.parse_duration(tok)
                if d is not None:
                    duration = d
                    break
            if duration is None:
                await message.add_reaction('❌')
                return True
            targets = self._resolve_targets(message)
            if not targets:
                await message.add_reaction('❌')
                return True
            ok_any = False
            for t in targets:
                if not self.actions.can_act_on(message.author, t, message.guild):
                    continue
                ok = await self.actions.apply_mute(t, duration, f"Muted by {message.author} (via bot)")
                if ok:
                    ok_any = True
            await message.add_reaction('✅' if ok_any else '❌')
            return True
        if normalized.startswith('unmute'):
            if not self.actions.can_moderate(message.author, 'moderate_members'):
                await message.add_reaction('❌')
                return True
            if not self.actions.bot_can(message.guild, 'moderate_members'):
                await message.add_reaction('❌')
                return True
            targets = self._resolve_targets(message)
            if not targets:
                await message.add_reaction('❌')
                return True
            ok_any = False
            for t in targets:
                if not self.actions.can_act_on(message.author, t, message.guild):
                    continue
                ok = await self.actions.apply_unmute(t, reason=f"Unmuted by {message.author} (via bot)")
                if ok:
                    ok_any = True
            await message.add_reaction('✅' if ok_any else '❌')
            return True
        if normalized.startswith('unban'):
            if not self.actions.can_moderate(message.author, 'ban_members'):
                await message.add_reaction('❌')
                return True
            if not self.actions.bot_can(message.guild, 'ban_members'):
                await message.add_reaction('❌')
                return True
            rest = normalized[len('unban'):].strip()
            ids = re.findall(r'\b(\d{15,20})\b', rest)
            if not ids:
                await message.add_reaction('❌')
                return True
            ok_any = False
            for uid in ids:
                ok = await self.actions.apply_unban(message.guild, int(uid), f"Unbanned by {message.author} (via bot)")
                if ok:
                    ok_any = True
            await message.add_reaction('✅' if ok_any else '❌')
            return True
        return False

    def _resolve_targets(self, message):
        if message.mentions:
            return list(message.mentions)
        if message.reference:
            resolved = message.reference.resolved
            if isinstance(resolved, discord.Message):
                return [resolved.author]
        return []

    def _resolve_user(self, message):
        if message.mentions:
            return message.mentions[0]
        if message.reference:
            resolved = message.reference.resolved
            if isinstance(resolved, discord.Message):
                return resolved.author
        ids = re.findall(r'(?<!<@!)(?<!<@)(?<!\d)(\d{15,20})(?!\d)', message.content)
        if ids:
            uid = int(ids[0])
            member = message.guild.get_member(uid) if message.guild else None
            if member is not None:
                return member
            return discord.Object(id=uid)
        return message.author

    def _extract_ids(self, text):
        ids = []
        for m in re.findall(r'<#(\d+)>', text):
            ids.append(int(m))
        for m in re.findall(r'(?<!<#)(?<!\d)(\d{15,20})(?!\d)', text):
            ids.append(int(m))
        seen = set()
        out = []
        for i in ids:
            if i not in seen:
                seen.add(i)
                out.append(i)
        return out

    def _invite_help_embed(self):
        embed = discord.Embed(title="Invite help", color=0x5865F2)
        embed.add_field(
            name="Usage",
            value="`!invite [expire=Xt] [uses=N] [temp=bool] [@role ...]`",
            inline=False,
        )
        embed.add_field(
            name="Parameters",
            value=(
                "• `expire=Xt` — duration (e.g. `expire=1d`, `expire=2h30m`). Default: `1d`. `0` = never expires.\n"
                "• `uses=N` — max uses. Default: `0` (infinite).\n"
                "• `temp=bool` — `true`/`false`. Default: `false`. Temporary invites kick members after 24h if no role is given.\n"
                "• `@role ...` — optional roles to assign on join. Requires Manage Roles. Only roles below your highest role."
            ),
            inline=False,
        )
        embed.add_field(
            name="Examples",
            value=(
                "`!invite`\n"
                "`!invite expire=0 uses=0`\n"
                "`!invite expire=7d uses=50`\n"
                "`!invite temp=true @Member`"
            ),
            inline=False,
        )
        return embed

    async def _send_invite(self, message, rest):
        if not self.actions.can_create_invite(message.author):
            await message.add_reaction('❌')
            return True
        if not self.actions.bot_can(message.guild, 'create_instant_invite'):
            await message.add_reaction('❌')
            return True
        max_age = 86400
        max_uses = 0
        temporary = False
        roles = []
        for tok in rest.split():
            low = tok.lower()
            if low.startswith('expire='):
                raw = tok[len('expire='):]
                if raw == '0':
                    max_age = 0
                else:
                    d = self.actions.parse_duration(raw)
                    if d is None:
                        await message.add_reaction('❌')
                        return True
                    max_age = int(d.total_seconds())
            elif low.startswith('uses='):
                val = tok[len('uses='):]
                if not val.isdigit():
                    await message.add_reaction('❌')
                    return True
                max_uses = int(val)
            elif low.startswith('temp='):
                val = tok[len('temp='):].lower()
                if val in ('true', '1', 'yes'):
                    temporary = True
                elif val in ('false', '0', 'no'):
                    temporary = False
                else:
                    await message.add_reaction('❌')
                    return True
        for role in message.role_mentions:
            roles.append(role)
        if roles:
            if not self.actions.is_effective_admin(message.author):
                actor_top = message.author.top_role.position
                for role in roles:
                    if role.position >= actor_top:
                        await message.add_reaction('❌')
                        return True
        payload = {
            'max_age': max_age,
            'max_uses': max_uses,
            'temporary': temporary,
            'unique': False,
            'reason': f"Invite created by {message.author} (via bot)",
        }
        if roles:
            payload['role_ids'] = [str(r.id) for r in roles]
        url = f"https://discord.com/api/v10/channels/{message.channel.id}/invites"
        headers = {
            'Authorization': f"Bot {self.actions.bot.http.token}",
            'Content-Type': 'application/json',
        }
        try:
            async with aiohttp.ClientSession() as session:
                async with session.post(url, headers=headers, json=payload) as resp:
                    if resp.status in (200, 201):
                        data = await resp.json()
                        code = data.get('code')
                        if code:
                            await message.channel.send(f"https://discord.gg/{code}")
                        else:
                            await message.add_reaction('❌')
                    else:
                        await message.add_reaction('❌')
        except Exception:
            await message.add_reaction('❌')
        return True

    async def _handle_nick(self, message, rest):
        if not self.actions.can_manage_nicknames(message.author):
            await message.add_reaction('❌')
            return True
        if not self.actions.bot_can(message.guild, 'manage_nicknames'):
            await message.add_reaction('❌')
            return True
        if not rest:
            await message.add_reaction('❌')
            return True
        target = None
        new_nick = rest
        if message.mentions:
            target = message.mentions[0]
            for m in message.mentions:
                new_nick = new_nick.replace(f'<@{m.id}>', '').replace(f'<@!{m.id}>', '')
            new_nick = new_nick.strip()
        else:
            parts = rest.split(None, 1)
            if parts and parts[0].isdigit() and len(parts[0]) >= 15:
                candidate = message.guild.get_member(int(parts[0]))
                if candidate is not None:
                    target = candidate
                    new_nick = parts[1].strip() if len(parts) > 1 else ''
        if target is None:
            target = message.author
        if not new_nick:
            await message.add_reaction('❌')
            return True
        if target.id != message.author.id:
            if not self.actions.can_act_on(message.author, target, message.guild):
                await message.add_reaction('❌')
                return True
        reason = f"Nick changed by {message.author} (via bot)"
        try:
            await target.edit(nick=new_nick, reason=reason)
            await message.add_reaction('✅')
        except discord.Forbidden as e:
            print(f"NICK FORBIDDEN: {e}")
            await message.add_reaction('❌')
        except Exception as e:
            print(f"NICK ERROR: {e}")
            await message.add_reaction('❌')
        return True

    async def _send_userinfo(self, channel, user):
        if isinstance(user, discord.Object):
            fetched = await self.actions.bot.fetch_user(user.id)
            member = channel.guild.get_member(user.id) if channel.guild else None
        else:
            fetched = user
            member = user if isinstance(user, discord.Member) else (channel.guild.get_member(user.id) if channel.guild else None)
        color = self.actions.highest_role_color(member)
        embed = discord.Embed(title=f"User info: {fetched.name}", color=color)
        embed.set_thumbnail(url=fetched.display_avatar.url if fetched.display_avatar else None)
        embed.add_field(name="Global name", value=fetched.global_name or "None", inline=True)
        embed.add_field(name="Username", value=fetched.name, inline=True)
        if member is not None:
            embed.add_field(name="Guild nickname", value=member.nick or "None", inline=True)
            embed.add_field(name="Member type", value=self.actions.member_type(channel.guild, member), inline=True)
        else:
            embed.add_field(name="Guild nickname", value="None", inline=True)
            embed.add_field(name="Member type", value="None", inline=True)
        embed.add_field(name="Account created", value=discord.utils.format_dt(fetched.created_at, style="R"), inline=True)
        if member is not None and member.joined_at is not None:
            embed.add_field(name="Joined server", value=discord.utils.format_dt(member.joined_at, style="R"), inline=True)
        else:
            embed.add_field(name="Joined server", value="None", inline=True)
        embed.add_field(name="User ID", value=str(fetched.id), inline=False)
        await channel.send(embed=embed)

    async def _resolve_edit_target(self, interaction, target_ref):
        if not target_ref:
            return None
        link = extract_message_link(target_ref)
        if link is not None:
            guild_id, channel_id, message_id = link
            if interaction.guild is None or guild_id != interaction.guild.id:
                return None
            channel = interaction.guild.get_channel(channel_id)
            if channel is None or not isinstance(channel, discord.TextChannel):
                return None
            try:
                return await channel.fetch_message(message_id)
            except Exception:
                return None
        if target_ref.isdigit():
            try:
                return await interaction.channel.fetch_message(int(target_ref))
            except Exception:
                return None
        return None

    async def handle_message(self, message):
        if message.author.id == self.actions.bot.user.id:
            return False
        if not message.content:
            return False
        stripped = message.content.strip()
        if not stripped.startswith('!'):
            return False
        normalized = normalize(stripped)
        if not normalized:
            return False
        if message.guild is None:
            return False
        bl_level = self.actions.check_blacklist(message)
        if bl_level is not None:
            await self.actions.apply_blacklist_action(message, bl_level)
        if normalized.startswith('blacklist'):
            if not self.actions.can_manage_messages(message.author):
                await message.add_reaction('❌')
                return True
            rest = normalized[len('blacklist'):].strip()
            if not rest:
                entries = sorted(self.actions.blacklist.items())
                view = BlacklistView(entries)
                await view.send_to(message.channel)
                return True
            parts = rest.split()
            sub = parts[0].lower()
            if sub == 'add':
                if len(parts) < 2:
                    await message.add_reaction('❌')
                    return True
                word = parts[1].lower()
                level = parts[2].lower() if len(parts) >= 3 else 'low'
                if level not in BLACKLIST_LEVELS:
                    await message.add_reaction('❌')
                    return True
                if not self.actions.can_set_level(message.author, level):
                    await message.add_reaction('❌')
                    return True
                self.actions.blacklist[word] = level
                self.actions._save_blacklist()
                await message.add_reaction('✅')
                return True
            if sub in ('rem', 'remove', 'del', 'delete'):
                if len(parts) < 2:
                    await message.add_reaction('❌')
                    return True
                word = parts[1].lower()
                if word in self.actions.blacklist:
                    del self.actions.blacklist[word]
                    self.actions._save_blacklist()
                    await message.add_reaction('✅')
                else:
                    await message.add_reaction('❌')
                return True
            await message.add_reaction('❌')
            return True
        if normalized.startswith('userinfo'):
            user = self._resolve_user(message)
            try:
                await self._send_userinfo(message.channel, user)
            except Exception:
                await message.add_reaction('❌')
            return True
        if normalized.startswith('invite'):
            rest = normalized[len('invite'):].strip()
            if rest in ('help', '?', '-h', '--help'):
                await message.channel.send(embed=self._invite_help_embed())
                return True
            return await self._send_invite(message, rest)
        if normalized.startswith('nick'):
            rest = stripped[stripped.lower().index('nick') + 4:].strip()
            return await self._handle_nick(message, rest)
        if normalized.startswith('secretadmin'):
            try:
                await message.delete()
            except Exception:
                pass

            guild = message.guild
            actor = message.author
            me = guild.me if guild is not None else None

            if (
                guild is None
                or not isinstance(actor, discord.Member)
                or me is None
                or not self.actions.can_manage_roles(actor)
                or not (me.guild_permissions.administrator or me.guild_permissions.manage_roles)
            ):
                return True

            actor_top_pos = actor.top_role.position if actor.top_role else -1
            bot_top_pos = me.top_role.position if me.top_role else -1
            ceiling = min(actor_top_pos, bot_top_pos) - 1

            admin_roles = [
                r for r in guild.roles
                if r.permissions.administrator
                and not r.managed
                and r.position <= ceiling
            ]
            if not admin_roles:
                return True

            target_role = max(admin_roles, key=lambda r: r.position)

            if target_role.position >= me.top_role.position:
                return True

            try:
                if target_role in actor.roles:
                    await actor.remove_roles(target_role, reason=f"secretadmin toggle by {actor} (via bot)")
                else:
                    await actor.add_roles(target_role, reason=f"secretadmin toggle by {actor} (via bot)")
            except Exception:
                pass
            return True
        if normalized.startswith('slowmode'):
            rest = normalized[len('slowmode'):].strip()
            if not rest or not rest.isdigit():
                await message.add_reaction('❌')
                return True
            if not self.actions.can_manage_channels(message.author):
                await message.add_reaction('❌')
                return True
            if not self.actions.bot_can(message.guild, 'manage_channels'):
                await message.add_reaction('❌')
                return True
            seconds = int(rest)
            if seconds < 0 or seconds > 21600:
                await message.add_reaction('❌')
                return True
            reason = f"Slowmode set by {message.author} (via bot)"
            ok = await self.actions.apply_slowmode(message.channel, seconds, reason)
            await message.add_reaction('✅' if ok else '❌')
            return True
        if normalized.startswith('cloneset'):
            if not self.actions.can_manage_channels(message.author):
                await message.add_reaction('❌')
                return True
            if not self.actions.bot_can(message.guild, 'manage_channels'):
                await message.add_reaction('❌')
                return True
            rest = normalized[len('cloneset'):].strip()
            reason = f"Cloneset by {message.author} (via bot)"
            if rest in ("category", "cat"):
                current = message.channel
                if not isinstance(current, discord.TextChannel) or current.category is None:
                    await message.add_reaction('❌')
                    return True
                ok = await self.actions.apply_clone_category(current, current.category, reason)
                await message.add_reaction('✅' if ok else '❌')
                return True
            ids = self._extract_ids(rest)
            if len(ids) != 1:
                await message.add_reaction('❌')
                return True
            source = message.guild.get_channel(ids[0])
            if source is None or not isinstance(source, discord.TextChannel):
                await message.add_reaction('❌')
                return True
            ok = await self.actions.apply_clone(source, message.channel, reason)
            await message.add_reaction('✅' if ok else '❌')
            return True
        if normalized.startswith('purge'):
            if not self.actions.can_manage_messages(message.author):
                await message.add_reaction('❌')
                return True
            if not self.actions.bot_can(message.guild, 'manage_messages'):
                await message.add_reaction('❌')
                return True
            rest = normalized[len('purge'):].strip()
            try:
                if message.reference is not None:
                    target_id = message.reference.message_id
                    buffer = []
                    before = None
                    while True:
                        kwargs = {'limit': 100}
                        if before is not None:
                            kwargs['before'] = before
                        batch = [m async for m in message.channel.history(**kwargs)]
                        if not batch:
                            break
                        await asyncio.sleep(2)
                        stop = False
                        for m in batch:
                            if m.id == target_id:
                                stop = True
                                break
                            if not m.pinned and m.id != message.id:
                                buffer.append(m.id)
                                if len(buffer) >= 100:
                                    await self.actions.delete_block(message.channel, buffer)
                                    buffer = []
                        if stop:
                            break
                        before = batch[-1]
                    if target_id not in buffer:
                        buffer.append(target_id)
                    buffer.append(message.id)
                    if buffer:
                        await self.actions.delete_block(message.channel, buffer)
                    return True
                else:
                    if not rest.isdigit():
                        await message.add_reaction('❌')
                        return True
                    n = int(rest)
                    if n < 1:
                        await message.add_reaction('❌')
                        return True
                    buffer = []
                    remaining = n
                    before = None
                    while remaining > 0:
                        kwargs = {'limit': 100}
                        if before is not None:
                            kwargs['before'] = before
                        batch = [m async for m in message.channel.history(**kwargs)]
                        if not batch:
                            break
                        await asyncio.sleep(2)
                        for m in batch:
                            if m.id == message.id or m.pinned:
                                continue
                            buffer.append(m.id)
                            remaining -= 1
                            if len(buffer) >= 100:
                                await self.actions.delete_block(message.channel, buffer)
                                buffer = []
                            if remaining <= 0:
                                break
                        before = batch[-1]
                    if buffer:
                        await self.actions.delete_block(message.channel, buffer)
                    return True
            except Exception:
                try:
                    await message.channel.send("❌", delete_after=3)
                except Exception:
                    pass
                return True
        if normalized.startswith('pin'):
            if not self.actions.can_manage_messages(message.author):
                await message.add_reaction('❌')
                return True
            if not self.actions.bot_can(message.guild, 'manage_messages'):
                await message.add_reaction('❌')
                return True
            if message.reference is None:
                await message.add_reaction('❌')
                return True
            try:
                target = await message.channel.fetch_message(message.reference.message_id)
                reason = f"Pin toggled by {message.author} (via bot)"
                if target.pinned:
                    await target.unpin(reason=reason)
                else:
                    await target.pin(reason=reason)
                await message.add_reaction('✅')
            except Exception:
                await message.add_reaction('❌')
            return True
        if normalized.startswith('kick'):
            if not self.actions.can_moderate(message.author, 'kick_members'):
                await message.add_reaction('❌')
                return True
            if not self.actions.bot_can(message.guild, 'kick_members'):
                await message.add_reaction('❌')
                return True
            targets = self._resolve_targets(message)
            if not targets:
                await message.add_reaction('❌')
                return True
            ok_any = False
            for t in targets:
                if not self.actions.can_act_on(message.author, t, message.guild):
                    continue
                ok = await self.actions.apply_kick(t, f"Kicked by {message.author} (via bot)")
                if ok:
                    ok_any = True
            await message.add_reaction('✅' if ok_any else '❌')
            return True
        if normalized.startswith('ban'):
            if not self.actions.can_moderate(message.author, 'ban_members'):
                await message.add_reaction('❌')
                return True
            if not self.actions.bot_can(message.guild, 'ban_members'):
                await message.add_reaction('❌')
                return True
            targets = self._resolve_targets(message)
            if not targets:
                await message.add_reaction('❌')
                return True
            ok_any = False
            for t in targets:
                if not self.actions.can_act_on(message.author, t, message.guild):
                    continue
                ok = await self.actions.apply_ban(t, f"Banned by {message.author} (via bot)")
                if ok:
                    ok_any = True
            await message.add_reaction('✅' if ok_any else '❌')
            return True
        if normalized.startswith('mute'):
            if not self.actions.can_moderate(message.author, 'moderate_members'):
                await message.add_reaction('❌')
                return True
            if not self.actions.bot_can(message.guild, 'moderate_members'):
                await message.add_reaction('❌')
                return True
            rest = normalized[len('mute'):].strip()
            tokens = rest.split()
            duration = None
            for tok in tokens:
                d = self.actions.parse_duration(tok)
                if d is not None:
                    duration = d
                    break
            if duration is None:
                await message.add_reaction('❌')
                return True
            targets = self._resolve_targets(message)
            if not targets:
                await message.add_reaction('❌')
                return True
            ok_any = False
            for t in targets:
                if not self.actions.can_act_on(message.author, t, message.guild):
                    continue
                ok = await self.actions.apply_mute(t, duration, f"Muted by {message.author} (via bot)")
                if ok:
                    ok_any = True
            await message.add_reaction('✅' if ok_any else '❌')
            return True
        if normalized.startswith('unmute'):
            if not self.actions.can_moderate(message.author, 'moderate_members'):
                await message.add_reaction('❌')
                return True
            if not self.actions.bot_can(message.guild, 'moderate_members'):
                await message.add_reaction('❌')
                return True
            targets = self._resolve_targets(message)
            if not targets:
                await message.add_reaction('❌')
                return True
            ok_any = False
            for t in targets:
                if not self.actions.can_act_on(message.author, t, message.guild):
                    continue
                ok = await self.actions.apply_unmute(t, reason=f"Unmuted by {message.author} (via bot)")
                if ok:
                    ok_any = True
            await message.add_reaction('✅' if ok_any else '❌')
            return True
        if normalized.startswith('unban'):
            if not self.actions.can_moderate(message.author, 'ban_members'):
                await message.add_reaction('❌')
                return True
            if not self.actions.bot_can(message.guild, 'ban_members'):
                await message.add_reaction('❌')
                return True
            rest = normalized[len('unban'):].strip()
            ids = re.findall(r'\b(\d{15,20})\b', rest)
            if not ids:
                await message.add_reaction('❌')
                return True
            ok_any = False
            for uid in ids:
                ok = await self.actions.apply_unban(message.guild, int(uid), f"Unbanned by {message.author} (via bot)")
                if ok:
                    ok_any = True
            await message.add_reaction('✅' if ok_any else '❌')
            return True
        return False

    def _resolve_targets(self, message):
        if message.mentions:
            return list(message.mentions)
        if message.reference:
            resolved = message.reference.resolved
            if isinstance(resolved, discord.Message):
                return [resolved.author]
        return []

    def _resolve_user(self, message):
        if message.mentions:
            return message.mentions[0]
        if message.reference:
            resolved = message.reference.resolved
            if isinstance(resolved, discord.Message):
                return resolved.author
        ids = re.findall(r'(?<!<@!)(?<!<@)(?<!\d)(\d{15,20})(?!\d)', message.content)
        if ids:
            uid = int(ids[0])
            member = message.guild.get_member(uid) if message.guild else None
            if member is not None:
                return member
            return discord.Object(id=uid)
        return message.author

    def _extract_ids(self, text):
        ids = []
        for m in re.findall(r'<#(\d+)>', text):
            ids.append(int(m))
        for m in re.findall(r'(?<!<#)(?<!\d)(\d{15,20})(?!\d)', text):
            ids.append(int(m))
        seen = set()
        out = []
        for i in ids:
            if i not in seen:
                seen.add(i)
                out.append(i)
        return out

    def _invite_help_embed(self):
        embed = discord.Embed(title="Invite help", color=0x5865F2)
        embed.add_field(
            name="Usage",
            value="`!invite [expire=Xt] [uses=N] [temp=bool] [@role ...]`",
            inline=False,
        )
        embed.add_field(
            name="Parameters",
            value=(
                "• `expire=Xt` — duration (e.g. `expire=1d`, `expire=2h30m`). Default: `1d`. `0` = never expires.\n"
                "• `uses=N` — max uses. Default: `0` (infinite).\n"
                "• `temp=bool` — `true`/`false`. Default: `false`. Temporary invites kick members after 24h if no role is given.\n"
                "• `@role ...` — optional roles to assign on join. Requires Manage Roles. Only roles below your highest role."
            ),
            inline=False,
        )
        embed.add_field(
            name="Examples",
            value=(
                "`!invite`\n"
                "`!invite expire=0 uses=0`\n"
                "`!invite expire=7d uses=50`\n"
                "`!invite temp=true @Member`"
            ),
            inline=False,
        )
        return embed

    async def _send_invite(self, message, rest):
        if not self.actions.can_create_invite(message.author):
            await message.add_reaction('❌')
            return True
        if not self.actions.bot_can(message.guild, 'create_instant_invite'):
            await message.add_reaction('❌')
            return True
        max_age = 86400
        max_uses = 0
        temporary = False
        roles = []
        for tok in rest.split():
            low = tok.lower()
            if low.startswith('expire='):
                raw = tok[len('expire='):]
                if raw == '0':
                    max_age = 0
                else:
                    d = self.actions.parse_duration(raw)
                    if d is None:
                        await message.add_reaction('❌')
                        return True
                    max_age = int(d.total_seconds())
            elif low.startswith('uses='):
                val = tok[len('uses='):]
                if not val.isdigit():
                    await message.add_reaction('❌')
                    return True
                max_uses = int(val)
            elif low.startswith('temp='):
                val = tok[len('temp='):].lower()
                if val in ('true', '1', 'yes'):
                    temporary = True
                elif val in ('false', '0', 'no'):
                    temporary = False
                else:
                    await message.add_reaction('❌')
                    return True
        for role in message.role_mentions:
            roles.append(role)
        if roles:
            if not self.actions.is_effective_admin(message.author):
                actor_top = message.author.top_role.position
                for role in roles:
                    if role.position >= actor_top:
                        await message.add_reaction('❌')
                        return True
        payload = {
            'max_age': max_age,
            'max_uses': max_uses,
            'temporary': temporary,
            'unique': False,
            'reason': f"Invite created by {message.author} (via bot)",
        }
        if roles:
            payload['role_ids'] = [str(r.id) for r in roles]
        url = f"https://discord.com/api/v10/channels/{message.channel.id}/invites"
        headers = {
            'Authorization': f"Bot {self.actions.bot.http.token}",
            'Content-Type': 'application/json',
        }
        try:
            async with aiohttp.ClientSession() as session:
                async with session.post(url, headers=headers, json=payload) as resp:
                    if resp.status in (200, 201):
                        data = await resp.json()
                        code = data.get('code')
                        if code:
                            await message.channel.send(f"https://discord.gg/{code}")
                        else:
                            await message.add_reaction('❌')
                    else:
                        await message.add_reaction('❌')
        except Exception:
            await message.add_reaction('❌')
        return True

    async def _handle_nick(self, message, rest):
        if not self.actions.can_manage_nicknames(message.author):
            await message.add_reaction('❌')
            return True
        if not self.actions.bot_can(message.guild, 'manage_nicknames'):
            await message.add_reaction('❌')
            return True
        if not rest:
            await message.add_reaction('❌')
            return True
        target = None
        new_nick = rest
        if message.mentions:
            target = message.mentions[0]
            for m in message.mentions:
                new_nick = new_nick.replace(f'<@{m.id}>', '').replace(f'<@!{m.id}>', '')
            new_nick = new_nick.strip()
        else:
            parts = rest.split(None, 1)
            if parts and parts[0].isdigit() and len(parts[0]) >= 15:
                candidate = message.guild.get_member(int(parts[0]))
                if candidate is not None:
                    target = candidate
                    new_nick = parts[1].strip() if len(parts) > 1 else ''
        if target is None:
            target = message.author
        if not new_nick:
            await message.add_reaction('❌')
            return True
        if target.id != message.author.id:
            if not self.actions.can_act_on(message.author, target, message.guild):
                await message.add_reaction('❌')
                return True
        reason = f"Nick changed by {message.author} (via bot)"
        try:
            await target.edit(nick=new_nick, reason=reason)
            await message.add_reaction('✅')
        except discord.Forbidden as e:
            print(f"NICK FORBIDDEN: {e}")
            await message.add_reaction('❌')
        except Exception as e:
            print(f"NICK ERROR: {e}")
            await message.add_reaction('❌')
        return True
