import json
import re
import time
import asyncio
import collections
from datetime import timedelta
import discord
import os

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
    def __init__(self, color, channel, role_labels, button_style, button_emoji, pic_url, pic_file, pic_pos, edit_target=None, edit_text_only=False, button_type="addrem", no_emb_text=None):
        super().__init__(title="Send embed")
        self.color = color
        self.channel = channel
        self.role_labels = role_labels
        self.button_style = button_style
        self.button_emoji = button_emoji
        self.pic_url = pic_url
        self.pic_file = pic_file
        self.pic_pos = pic_pos
        self.edit_target = edit_target
        self.edit_text_only = edit_text_only
        self.button_type = button_type if button_type in ("addrem", "add", "rem", "select") else "addrem"
        self.no_emb_text = no_emb_text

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
            required=False,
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
            description=str(self.text.value) if self.text.value else None,
            color=self.color,
        )
        if self.footer.value:
            embed.set_footer(text=str(self.footer.value))

        file = None
        image_url = None
        if self.pic_file:
            file = await self.pic_file.to_file()
            image_url = f"attachment://{file.filename}"
        elif self.pic_url:
            image_url = self.pic_url

        if image_url:
            if self.pic_pos == "image":
                embed.set_image(url=image_url)
            else:
                embed.set_thumbnail(url=image_url)

        if self.edit_target is not None:
            view = None
            if not self.edit_text_only:
                view = RoleButtonsView(self.role_labels, self.button_style, self.button_emoji, self.button_type) if self.role_labels else None
            try:
                if file:
                    await self.edit_target.edit(content=self.no_emb_text or None, embed=embed, view=view, attachments=[file])
                else:
                    await self.edit_target.edit(content=self.no_emb_text or None, embed=embed, view=view)
            except Exception:
                await interaction.response.send_message("❌ Could not edit message.", ephemeral=True)
                return
            await interaction.response.send_message("✅", ephemeral=True)
            return

        view = RoleButtonsView(self.role_labels, self.button_style, self.button_emoji, self.button_type) if self.role_labels else None
        try:
            if file:
                await self.channel.send(content=self.no_emb_text or None, embed=embed, view=view, file=file)
            else:
                await self.channel.send(content=self.no_emb_text or None, embed=embed, view=view)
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