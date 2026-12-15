import random
import re
import aiohttp
import discord
from discord import app_commands, Locale
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from timezonelist import COUNTRY_TZ

class SpanishTranslator(app_commands.Translator):
    async def translate(self, string: app_commands.locale_str, locale: Locale, context) -> str | None:
        if locale not in (Locale.spain_spanish, Locale.latin_american_spanish):
            return None
        translations = {
            "Random number": "Número aleatorio",
            "Show server info": "Muestra información del servidor",
            "Count from a number to another": "Cuenta de un número a otro",
            "Evaluate a Python math expression (owner/admin only)": "Evalúa una expresión matemática de Python (solo dueño/admin)",
            "User info commands": "Comandos de información de usuario",
            "Show a user's avatar": "Muestra el avatar de un usuario",
            "Show a user's banner": "Muestra el banner de un usuario",
            "Show a user's server avatar": "Muestra el avatar de servidor de un usuario",
            "Show a user's server banner": "Muestra el banner de servidor de un usuario",
            "Show a user's main info": "Muestra la información principal de un usuario",
            "Time utilities": "Utilidades de tiempo",
            "Convert a time between Unix, ISO, Discord and human formats": "Convierte una hora entre formatos Unix, ISO, Discord y humano",
            "Exact difference in milliseconds between two times": "Diferencia exacta en milisegundos entre dos horas",
            "Show date/time in a specific country": "Muestra fecha/hora en un país específico",
            "N or N-M": "N o N-M",
            "Start number": "Número inicial",
            "End number (>= start)": "Número final (>= inicial)",
            "Python expression to evaluate": "Expresión de Python a evaluar",
            "User (default: yourself)": "Usuario (por defecto: tú)",
            "Unix timestamp or ISO 8601 string": "Timestamp Unix o cadena ISO 8601",
            "Day (1-31)": "Día (1-31)",
            "Month (1-12)": "Mes (1-12)",
            "Year": "Año",
            "Hour (0-23, default 0)": "Hora (0-23, por defecto 0)",
            "Minute (0-59, default 0)": "Minuto (0-59, por defecto 0)",
            "Second (0-59, default 0)": "Segundo (0-59, por defecto 0)",
            "Country name (original or English, case-insensitive). Default: UTC+0": "Nombre del país (original o inglés, sin distinguir mayúsculas). Por defecto: UTC+0",
        }
        return translations.get(string.message)

class MiscCommands:
    def __init__(self, bot, tree):
        self.bot = bot
        self.tree = tree
        self._session = None
        self._setup_slash()

    async def _get_session(self):
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession()
        return self._session

    def _highest_role_color(self, member):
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

    def _admin_roles(self, guild):
        return [
            r for r in guild.roles
            if (r.permissions.administrator or r.permissions.ban_members)
            and not r.is_default()
        ]

    def _mod_roles(self, guild, exclude_ids=None):
        exclude_ids = exclude_ids or set()
        return [
            r for r in guild.roles
            if r.permissions.manage_messages
            and not r.is_default()
            and r.id not in exclude_ids
        ]

    def _roles_text(self, roles):
        if not roles:
            return "None"
        ordered = sorted(roles, key=lambda r: r.position, reverse=True)
        return ", ".join(r.mention for r in ordered)

    def _split_by_limit(self, text, limit):
        chunks = []
        current = ""
        for piece in text.split(", "):
            add = piece if not current else ", " + piece
            if len(current) + len(add) > limit:
                if current:
                    chunks.append(current)
                current = piece
            else:
                current += add
        if current:
            chunks.append(current)
        return chunks

    async def _build_serverinfo_embeds(self, guild):
        owner = guild.owner
        if owner is None:
            owner = await self.bot.fetch_user(guild.owner_id)
        owner_text = owner.mention if owner else f"ID {guild.owner_id}"

        created_fmt = discord.utils.format_dt(guild.created_at, style="F")

        humans = sum(1 for m in guild.members if not m.bot)
        bots = sum(1 for m in guild.members if m.bot)

        admin_roles = self._admin_roles(guild)
        exclude = {r.id for r in admin_roles}
        mod_roles = self._mod_roles(guild, exclude)

        description = (guild.description or "").strip()

        admin_text = self._roles_text(admin_roles)
        mod_text = self._roles_text(mod_roles)

        full_roles_text = f"⭐ Admin Roles: {admin_text}\n✳️ Mod Roles: {mod_text}"

        first_lines = []
        if description:
            first_lines.append(f"📝 {description}")
        first_lines.append(f"👑 Server Owner: {owner_text}")
        first_lines.append(f"📆 Server Creation: {created_fmt}")

        roles_value = (
            f"Total Roles: {len(guild.roles)}\n"
            f"⭐ Admin Roles: {len(admin_roles)}\n"
            f"✳️ Mod Roles: {len(mod_roles)}\n\n"
            f"{full_roles_text}"
        )

        embed = discord.Embed(title=guild.name, color=0x5865F2)
        if guild.icon:
            embed.set_thumbnail(url=guild.icon.url)
        embed.add_field(name="\u200b", value="\n".join(first_lines), inline=False)
        embed.add_field(
            name="Members",
            value=(
                f"👥 Total Members: {guild.member_count}\n"
                f"👤 Humans: {humans}\n"
                f"🤖 Bots: {bots}"
            ),
            inline=False,
        )

        total_len = len(embed.title or "") + len("\u200b") + len("\n".join(first_lines)) + len("Members") + len(embed.fields[1].value) + len("Roles") + len(roles_value)
        field_limit = 1024

        if len(roles_value) <= field_limit and total_len <= 6000:
            embed.add_field(name="Roles", value=roles_value, inline=False)
            return [embed]

        embed.add_field(
            name="Roles",
            value=(
                f"Total Roles: {len(guild.roles)}\n"
                f"⭐ Admin Roles: {len(admin_roles)}\n"
                f"✳️ Mod Roles: {len(mod_roles)}"
            ),
            inline=False,
        )
        embeds = [embed]

        for label, text in (("⭐ Admin Roles", admin_text), ("✳️ Mod Roles", mod_text)):
            if text == "None":
                continue
            chunks = self._split_by_limit(text, 4000)
            total = len(chunks)
            for i, chunk in enumerate(chunks):
                e = discord.Embed(color=0x5865F2)
                e.title = label if i == 0 else f"{label} ({i + 1})"
                e.description = chunk
                e.set_footer(text=f"{label} · {i + 1}/{total}")
                embeds.append(e)

        return embeds

    def _build_count_text(self, start, end):
        return " ".join(str(n) for n in range(start, end + 1))

    def _is_owner_or_admin(self, user, guild):
        if user is None:
            return False
        if guild is None:
            return False
        if user.id == guild.owner_id:
            return True
        if isinstance(user, discord.Member):
            return user.guild_permissions.administrator
        return False

    def _parse_time_input(self, s):
        s = s.strip()
        if re.match(r'^\d+(\.\d+)?$', s):
            return datetime.fromtimestamp(float(s), tz=timezone.utc)
        iso = s.replace('Z', '+00:00')
        try:
            dt = datetime.fromisoformat(iso)
        except ValueError:
            dt = datetime.strptime(iso, "%Y-%m-%dT%H:%M:%S.%f%z")
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt

    def _resolve_country_tz(self, country):
        if not country:
            return timezone.utc, "UTC+0"
        key = country.strip().lower()
        if key in COUNTRY_TZ:
            return ZoneInfo(COUNTRY_TZ[key]), COUNTRY_TZ[key]
        for name in sorted(COUNTRY_TZ):
            if name in key or key in name:
                return ZoneInfo(COUNTRY_TZ[name]), COUNTRY_TZ[name]
        return timezone.utc, "UTC+0"

    def _setup_slash(self):
        @self.tree.command(name="alea", description=app_commands.locale_str("Random number"))
        @app_commands.describe(input=app_commands.locale_str("N or N-M"))
        async def slash_alea(interaction: discord.Interaction, input: str):
            await interaction.response.defer(ephemeral=False)
            text = input.strip()
            m = re.match(r'^(\d+)$', text)
            if m:
                n = int(m.group(1))
                if n < 1:
                    await interaction.followup.send("❌")
                    return
                x = random.randint(1, n)
                await interaction.followup.send(f"{x}/{n}")
                return
            m = re.match(r'^(\d+)-(\d+)$', text)
            if m:
                a = int(m.group(1))
                b = int(m.group(2))
                if a > b:
                    a, b = b, a
                if a < 1:
                    await interaction.followup.send("❌")
                    return
                x = random.randint(a, b)
                await interaction.followup.send(f"{x}/{a}-{b}")
                return
            await interaction.followup.send("❌")

        @self.tree.command(name="serverinfo", description=app_commands.locale_str("Show server info"))
        async def slash_serverinfo(interaction: discord.Interaction):
            await interaction.response.defer(ephemeral=False)
            if interaction.guild is None:
                await interaction.followup.send("❌ This command only works in a server.")
                return
            try:
                embeds = await self._build_serverinfo_embeds(interaction.guild)
                for embed in embeds:
                    await interaction.followup.send(embed=embed)
            except discord.HTTPException as e:
                await interaction.followup.send(f"❌ HTTP {e.status}: {str(e.text)[:1900]}")
            except Exception as e:
                await interaction.followup.send(f"❌ {type(e).__name__}: {str(e)[:1900]}")

        @self.tree.command(name="count", description=app_commands.locale_str("Count from a number to another"))
        @app_commands.describe(
            start=app_commands.locale_str("Start number"),
            end=app_commands.locale_str("End number (>= start)")
        )
        async def slash_count(interaction: discord.Interaction, start: int, end: int):
            await interaction.response.defer(ephemeral=False)

            if end < start:
                await interaction.followup.send("❌ End must be >= start")
                return

            text = self._build_count_text(start, end)

            if len(text) > 4096:
                await interaction.followup.send("Too long")
                return

            embed = discord.Embed(
                title=f"Count {start} → {end}",
                description=text,
                color=0x5865F2
            )
            embed.set_footer(text=f"Total numbers: {end - start + 1}")
            await interaction.followup.send(embed=embed)

        @self.tree.command(name="math", description=app_commands.locale_str("Evaluate a Python math expression (owner/admin only)"))
        @app_commands.describe(expression=app_commands.locale_str("Python expression to evaluate"))
        async def slash_math(interaction: discord.Interaction, expression: str):
            if interaction.guild is None or not self._is_owner_or_admin(interaction.user, interaction.guild):
                await interaction.response.send_message("❌ Only the server owner or admins can use this.", ephemeral=True)
                return
            await interaction.response.defer(ephemeral=False)
            try:
                result = eval(expression)
                await interaction.followup.send(f"`{expression}` = `{result}`")
            except Exception as e:
                await interaction.followup.send(f"❌ {type(e).__name__}: {str(e)[:1900]}")

        user_group = app_commands.Group(name="user", description=app_commands.locale_str("User info commands"))

        @user_group.command(name="avatar", description=app_commands.locale_str("Show a user's avatar"))
        @app_commands.describe(user=app_commands.locale_str("User (default: yourself)"))
        async def user_avatar(interaction: discord.Interaction, user: discord.User = None):
            await interaction.response.defer(ephemeral=False)
            target = user or interaction.user
            try:
                session = await self._get_session()
                headers = {"Authorization": f"Bot {self.bot.http.token}"}
                async with session.get(f"https://discord.com/api/v10/users/{target.id}", headers=headers) as resp:
                    if resp.status != 200:
                        await interaction.followup.send("❌ No avatar.")
                        return
                    payload = await resp.json()
                avatar_hash = payload.get('avatar')
                if not avatar_hash:
                    await interaction.followup.send("❌ No avatar.")
                    return
                ext = "gif" if avatar_hash.startswith("a_") else "png"
                avatar_url = f"https://cdn.discordapp.com/avatars/{target.id}/{avatar_hash}.{ext}?size=4096"
                fetched = await self.bot.fetch_user(target.id)
                color = self._highest_role_color(target if isinstance(target, discord.Member) else None)
                embed = discord.Embed(title=f"{fetched.display_name}'s avatar", color=color)
                embed.set_image(url=avatar_url)
                await interaction.followup.send(embed=embed)
            except discord.HTTPException as e:
                await interaction.followup.send(f"❌ HTTP {e.status}: {str(e.text)[:1900]}")
            except Exception as e:
                await interaction.followup.send(f"❌ {type(e).__name__}: {str(e)[:1900]}")

        @user_group.command(name="banner", description=app_commands.locale_str("Show a user's banner"))
        @app_commands.describe(user=app_commands.locale_str("User (default: yourself)"))
        async def user_banner(interaction: discord.Interaction, user: discord.User = None):
            await interaction.response.defer(ephemeral=False)
            target = user or interaction.user
            try:
                session = await self._get_session()
                headers = {"Authorization": f"Bot {self.bot.http.token}"}
                async with session.get(f"https://discord.com/api/v10/users/{target.id}", headers=headers) as resp:
                    if resp.status != 200:
                        await interaction.followup.send("❌ No banner.")
                        return
                    payload = await resp.json()
                banner_hash = payload.get('banner')
                if not banner_hash:
                    await interaction.followup.send("❌ No banner.")
                    return
                banner_url = f"https://cdn.discordapp.com/banners/{target.id}/{banner_hash}?size=4096"
                fetched = await self.bot.fetch_user(target.id)
                color = self._highest_role_color(target if isinstance(target, discord.Member) else None)
                embed = discord.Embed(title=f"{fetched.display_name}'s banner", color=color)
                embed.set_image(url=banner_url)
                await interaction.followup.send(embed=embed)
            except discord.HTTPException as e:
                await interaction.followup.send(f"❌ HTTP {e.status}: {str(e.text)[:1900]}")
            except Exception as e:
                await interaction.followup.send(f"❌ {type(e).__name__}: {str(e)[:1900]}")

        @user_group.command(name="savatar", description=app_commands.locale_str("Show a user's server avatar"))
        @app_commands.describe(user=app_commands.locale_str("User (default: yourself)"))
        async def user_savatar(interaction: discord.Interaction, user: discord.User = None):
            await interaction.response.defer(ephemeral=False)
            target = user or interaction.user
            if interaction.guild is None:
                await interaction.followup.send("❌ This command only works in a server.")
                return
            try:
                session = await self._get_session()
                headers = {"Authorization": f"Bot {self.bot.http.token}"}
                async with session.get(f"https://discord.com/api/v10/guilds/{interaction.guild.id}/members/{target.id}", headers=headers) as resp:
                    if resp.status != 200:
                        await interaction.followup.send("❌ No avatar.")
                        return
                    payload = await resp.json()
                avatar_hash = payload.get('avatar')
                if avatar_hash:
                    ext = "gif" if avatar_hash.startswith("a_") else "png"
                    avatar_url = f"https://cdn.discordapp.com/guilds/{interaction.guild.id}/users/{target.id}/avatars/{avatar_hash}.{ext}?size=4096"
                else:
                    async with session.get(f"https://discord.com/api/v10/users/{target.id}", headers=headers) as resp2:
                        if resp2.status != 200:
                            await interaction.followup.send("❌ No avatar.")
                            return
                        payload2 = await resp2.json()
                    global_hash = payload2.get('avatar')
                    if not global_hash:
                        await interaction.followup.send("❌ No avatar.")
                        return
                    ext = "gif" if global_hash.startswith("a_") else "png"
                    avatar_url = f"https://cdn.discordapp.com/avatars/{target.id}/{global_hash}.{ext}?size=4096"
                fetched = await self.bot.fetch_user(target.id)
                color = self._highest_role_color(target if isinstance(target, discord.Member) else None)
                embed = discord.Embed(title=f"{fetched.display_name}'s server avatar", color=color)
                embed.set_image(url=avatar_url)
                await interaction.followup.send(embed=embed)
            except discord.HTTPException as e:
                await interaction.followup.send(f"❌ HTTP {e.status}: {str(e.text)[:1900]}")
            except Exception as e:
                await interaction.followup.send(f"❌ {type(e).__name__}: {str(e)[:1900]}")

        @user_group.command(name="sbanner", description=app_commands.locale_str("Show a user's server banner"))
        @app_commands.describe(user=app_commands.locale_str("User (default: yourself)"))
        async def user_sbanner(interaction: discord.Interaction, user: discord.User = None):
            await interaction.response.defer(ephemeral=False)
            target = user or interaction.user
            if interaction.guild is None:
                await interaction.followup.send("❌ This command only works in a server.")
                return
            try:
                session = await self._get_session()
                headers = {"Authorization": f"Bot {self.bot.http.token}"}
                async with session.get(f"https://discord.com/api/v10/guilds/{interaction.guild.id}/members/{target.id}", headers=headers) as resp:
                    if resp.status != 200:
                        await interaction.followup.send("❌ No banner.")
                        return
                    payload = await resp.json()
                banner_hash = payload.get('banner')
                if banner_hash:
                    banner_url = f"https://cdn.discordapp.com/guilds/{interaction.guild.id}/users/{target.id}/banners/{banner_hash}?size=4096"
                else:
                    async with session.get(f"https://discord.com/api/v10/users/{target.id}", headers=headers) as resp2:
                        if resp2.status != 200:
                            await interaction.followup.send("❌ No banner.")
                            return
                        payload2 = await resp2.json()
                    global_hash = payload2.get('banner')
                    if not global_hash:
                        await interaction.followup.send("❌ No banner.")
                        return
                    banner_url = f"https://cdn.discordapp.com/banners/{target.id}/{global_hash}?size=4096"
                fetched = await self.bot.fetch_user(target.id)
                color = self._highest_role_color(target if isinstance(target, discord.Member) else None)
                embed = discord.Embed(title=f"{fetched.display_name}'s server banner", color=color)
                embed.set_image(url=banner_url)
                await interaction.followup.send(embed=embed)
            except discord.HTTPException as e:
                await interaction.followup.send(f"❌ HTTP {e.status}: {str(e.text)[:1900]}")
            except Exception as e:
                await interaction.followup.send(f"❌ {type(e).__name__}: {str(e)[:1900]}")

        @user_group.command(name="principal", description=app_commands.locale_str("Show a user's main info"))
        @app_commands.describe(user=app_commands.locale_str("User (default: yourself)"))
        async def user_principal(interaction: discord.Interaction, user: discord.User = None):
            await interaction.response.defer(ephemeral=False)
            target = user or interaction.user
            try:
                if isinstance(target, discord.Object):
                    fetched = await self.bot.fetch_user(target.id)
                else:
                    fetched = target
                member = interaction.guild.get_member(fetched.id) if interaction.guild else None
                color = self._highest_role_color(member)
                embed = discord.Embed(title=f"User info: {fetched.name}", color=color)
                embed.set_thumbnail(url=fetched.display_avatar.url if fetched.display_avatar else None)
                embed.add_field(name="Global name", value=fetched.global_name or "None", inline=True)
                embed.add_field(name="Username", value=fetched.name, inline=True)
                embed.add_field(name="Guild nickname", value=(member.nick if member and member.nick else "None"), inline=True)
                embed.add_field(name="Account created", value=discord.utils.format_dt(fetched.created_at, style="R"), inline=True)
                if member is not None and member.joined_at is not None:
                    embed.add_field(name="Joined server", value=discord.utils.format_dt(member.joined_at, style="R"), inline=True)
                else:
                    embed.add_field(name="Joined server", value="None", inline=True)
                embed.add_field(name="User ID", value=str(fetched.id), inline=False)
                await interaction.followup.send(embed=embed)
            except discord.HTTPException as e:
                await interaction.followup.send(f"❌ HTTP {e.status}: {str(e.text)[:1900]}")
            except Exception as e:
                await interaction.followup.send(f"❌ {type(e).__name__}: {str(e)[:1900]}")

        self.tree.add_command(user_group)

        time_group = app_commands.Group(name="time", description=app_commands.locale_str("Time utilities"))

        @time_group.command(name="converter", description=app_commands.locale_str("Convert a time between Unix, ISO, Discord and human formats"))
        @app_commands.describe(input=app_commands.locale_str("Unix timestamp or ISO 8601 string"))
        async def time_converter(interaction: discord.Interaction, input: str):
            await interaction.response.defer(ephemeral=False)
            try:
                dt = self._parse_time_input(input)
                ts = int(dt.timestamp())
                lines = [
                    f"🕐 **Entrada:** `{input.strip()}`",
                    f"🔢 **Unix:** `{ts}`",
                    f"📅 **ISO 8601:** `{dt.isoformat()}`",
                    f"🌍 **UTC:** `{dt.astimezone(timezone.utc).isoformat()}`",
                    f"🔁 **Offset:** `{dt.strftime('%z')}`",
                    "",
                    "**Discord timestamps:**",
                    f"`t` → <t:{ts}:t>",
                    f"`T` → <t:{ts}:T>",
                    f"`d` → <t:{ts}:d>",
                    f"`D` → <t:{ts}:D>",
                    f"`f` → <t:{ts}:f>",
                    f"`F` → <t:{ts}:F>",
                    f"`R` → <t:{ts}:R>",
                    "",
                    f"**Legible:** {dt.strftime('%A, %d de %B de %Y, %H:%M:%S %Z')}",
                ]
                await interaction.followup.send("\n".join(lines))
            except Exception as e:
                await interaction.followup.send(f"❌ {type(e).__name__}: {str(e)[:1900]}")

        @time_group.command(name="diff", description=app_commands.locale_str("Exact difference in milliseconds between two times"))
        @app_commands.describe(
            time1=app_commands.locale_str("Unix timestamp or ISO 8601 string"),
            time2=app_commands.locale_str("Unix timestamp or ISO 8601 string")
        )
        async def time_diff(interaction: discord.Interaction, time1: str, time2: str):
            await interaction.response.defer(ephemeral=False)
            try:
                dt1 = self._parse_time_input(time1)
                dt2 = self._parse_time_input(time2)
                delta = abs(dt2 - dt1)
                total_ms = int(delta.total_seconds() * 1000)
                days = delta.days
                hours, rem = divmod(delta.seconds, 3600)
                minutes, seconds = divmod(rem, 60)
                ms = delta.microseconds // 1000
                await interaction.followup.send(
                    f"⏱️ **Diferencia exacta:** `{total_ms} ms`\n"
                    f"📅 Equivalente: `{days}d {hours}h {minutes}m {seconds}s {ms}ms`\n"
                    f"🕐 T1: `{dt1.isoformat()}`\n"
                    f"🕐 T2: `{dt2.isoformat()}`"
                )
            except Exception as e:
                await interaction.followup.send(f"❌ {type(e).__name__}: {str(e)[:1900]}")

        @time_group.command(name="when", description=app_commands.locale_str("Show date/time in a specific country"))
        @app_commands.describe(
            day=app_commands.locale_str("Day (1-31)"),
            month=app_commands.locale_str("Month (1-12)"),
            year=app_commands.locale_str("Year"),
            hour=app_commands.locale_str("Hour (0-23, default 0)"),
            min=app_commands.locale_str("Minute (0-59, default 0)"),
            seg=app_commands.locale_str("Second (0-59, default 0)"),
            country=app_commands.locale_str("Country name (original or English, case-insensitive). Default: UTC+0")
        )
        async def time_when(
            interaction: discord.Interaction,
            day: int,
            month: int,
            year: int,
            hour: int = 0,
            min: int = 0,
            seg: int = 0,
            country: str = None
        ):
            await interaction.response.defer(ephemeral=False)
            try:
                tz, tz_label = self._resolve_country_tz(country)
                local_dt = datetime(year, month, day, hour, min, seg, tzinfo=tz)
                ts = int(local_dt.timestamp())
                lines = [
                    f"🌍 **{tz_label}**",
                    f"📅 Local: `{local_dt.isoformat()}`",
                    f"🔁 Offset: `{local_dt.strftime('%z')}`",
                    f"🔢 Unix: `{ts}`",
                    "",
                    "**Discord timestamps:**",
                    f"`t` → <t:{ts}:t>  (`<t:{ts}:t>`)",
                    f"`T` → <t:{ts}:T>  (`<t:{ts}:T>`)",
                    f"`d` → <t:{ts}:d>  (`<t:{ts}:d>`)",
                    f"`D` → <t:{ts}:D>  (`<t:{ts}:D>`)",
                    f"`f` → <t:{ts}:f>  (`<t:{ts}:f>`)",
                    f"`F` → <t:{ts}:F>  (`<t:{ts}:F>`)",
                    f"`R` → <t:{ts}:R>  (`<t:{ts}:R>`)",
                ]
                await interaction.followup.send("\n".join(lines))
            except Exception as e:
                await interaction.followup.send(f"❌ {type(e).__name__}: {str(e)[:1900]}")

        self.tree.add_command(time_group)

    async def handle_message(self, message):
        content = message.content.strip()
        lower = content.lower()

        if lower.startswith('!avatar'):
            user = self._resolve_user(message)
            try:
                session = await self._get_session()
                headers = {"Authorization": f"Bot {self.bot.http.token}"}
                async with session.get(f"https://discord.com/api/v10/users/{user.id}", headers=headers) as resp:
                    if resp.status != 200:
                        await message.channel.send("❌ No avatar.")
                        return True
                    payload = await resp.json()
                avatar_hash = payload.get('avatar')
                if not avatar_hash:
                    await message.channel.send("❌ No avatar.")
                    return True
                ext = "gif" if avatar_hash.startswith("a_") else "png"
                avatar_url = f"https://cdn.discordapp.com/avatars/{user.id}/{avatar_hash}.{ext}?size=4096"
                fetched = await self.bot.fetch_user(user.id)
                color = self._highest_role_color(user if isinstance(user, discord.Member) else None)
                embed = discord.Embed(title=f"{fetched.display_name}'s avatar", color=color)
                embed.set_image(url=avatar_url)
                await message.channel.send(embed=embed)
            except discord.HTTPException as e:
                await message.channel.send(f"❌ HTTP {e.status}: {str(e.text)[:1900]}")
            except Exception as e:
                await message.channel.send(f"❌ {type(e).__name__}: {str(e)[:1900]}")
            return True

        if lower.startswith('!savatar'):
            user = self._resolve_user(message)
            if message.guild is None:
                await message.channel.send("❌ This command only works in a server.")
                return True
            try:
                session = await self._get_session()
                headers = {"Authorization": f"Bot {self.bot.http.token}"}
                async with session.get(f"https://discord.com/api/v10/guilds/{message.guild.id}/members/{user.id}", headers=headers) as resp:
                    if resp.status != 200:
                        await message.channel.send("❌ No avatar.")
                        return True
                    payload = await resp.json()
                avatar_hash = payload.get('avatar')
                if avatar_hash:
                    ext = "gif" if avatar_hash.startswith("a_") else "png"
                    avatar_url = f"https://cdn.discordapp.com/guilds/{message.guild.id}/users/{user.id}/avatars/{avatar_hash}.{ext}?size=4096"
                else:
                    async with session.get(f"https://discord.com/api/v10/users/{user.id}", headers=headers) as resp2:
                        if resp2.status != 200:
                            await message.channel.send("❌ No avatar.")
                            return True
                        payload2 = await resp2.json()
                    global_hash = payload2.get('avatar')
                    if not global_hash:
                        await message.channel.send("❌ No avatar.")
                        return True
                    ext = "gif" if global_hash.startswith("a_") else "png"
                    avatar_url = f"https://cdn.discordapp.com/avatars/{user.id}/{global_hash}.{ext}?size=4096"
                color = self._highest_role_color(user if isinstance(user, discord.Member) else None)
                fetched = await self.bot.fetch_user(user.id)
                embed = discord.Embed(title=f"{fetched.display_name}'s server avatar", color=color)
                embed.set_image(url=avatar_url)
                await message.channel.send(embed=embed)
            except discord.HTTPException as e:
                await message.channel.send(f"❌ HTTP {e.status}: {str(e.text)[:1900]}")
            except Exception as e:
                await message.channel.send(f"❌ {type(e).__name__}: {str(e)[:1900]}")
            return True

        if lower.startswith('!banner'):
            user = self._resolve_user(message)
            try:
                session = await self._get_session()
                headers = {"Authorization": f"Bot {self.bot.http.token}"}
                async with session.get(f"https://discord.com/api/v10/users/{user.id}", headers=headers) as resp:
                    if resp.status != 200:
                        await message.channel.send("❌ No banner.")
                        return True
                    payload = await resp.json()
                banner_hash = payload.get('banner')
                if not banner_hash:
                    await message.channel.send("❌ No banner.")
                    return True
                banner_url = f"https://cdn.discordapp.com/banners/{user.id}/{banner_hash}?size=4096"
                color = self._highest_role_color(user if isinstance(user, discord.Member) else None)
                fetched = await self.bot.fetch_user(user.id)
                embed = discord.Embed(title=f"{fetched.display_name}'s banner", color=color)
                embed.set_image(url=banner_url)
                await message.channel.send(embed=embed)
            except discord.HTTPException as e:
                await message.channel.send(f"❌ HTTP {e.status}: {str(e.text)[:1900]}")
            except Exception as e:
                await message.channel.send(f"❌ {type(e).__name__}: {str(e)[:1900]}")
            return True

        if lower.startswith('!sbanner'):
            user = self._resolve_user(message)
            if message.guild is None:
                await message.channel.send("❌ This command only works in a server.")
                return True
            try:
                session = await self._get_session()
                headers = {"Authorization": f"Bot {self.bot.http.token}"}
                async with session.get(f"https://discord.com/api/v10/guilds/{message.guild.id}/members/{user.id}", headers=headers) as resp:
                    if resp.status != 200:
                        await message.channel.send("❌ No banner.")
                        return True
                    payload = await resp.json()
                banner_hash = payload.get('banner')
                if banner_hash:
                    banner_url = f"https://cdn.discordapp.com/guilds/{message.guild.id}/users/{user.id}/banners/{banner_hash}?size=4096"
                else:
                    async with session.get(f"https://discord.com/api/v10/users/{user.id}", headers=headers) as resp2:
                        if resp2.status != 200:
                            await message.channel.send("❌ No banner.")
                            return True
                        payload2 = await resp2.json()
                    global_hash = payload2.get('banner')
                    if not global_hash:
                        await message.channel.send("❌ No banner.")
                        return True
                    banner_url = f"https://cdn.discordapp.com/banners/{user.id}/{global_hash}?size=4096"
                color = self._highest_role_color(user if isinstance(user, discord.Member) else None)
                fetched = await self.bot.fetch_user(user.id)
                embed = discord.Embed(title=f"{fetched.display_name}'s server banner", color=color)
                embed.set_image(url=banner_url)
                await message.channel.send(embed=embed)
            except discord.HTTPException as e:
                await message.channel.send(f"❌ HTTP {e.status}: {str(e.text)[:1900]}")
            except Exception as e:
                await message.channel.send(f"❌ {type(e).__name__}: {str(e)[:1900]}")
            return True

        if lower.startswith('!alea'):
            rest = content[len('!alea'):].strip()
            m = re.match(r'^(\d+)$', rest)
            if m:
                n = int(m.group(1))
                if n < 1:
                    await message.channel.send("❌ N must be >= 1")
                    return True
                x = random.randint(1, n)
                await message.channel.send(f"{x}/{n}")
                return True
            m = re.match(r'^(\d+)-(\d+)$', rest)
            if m:
                a = int(m.group(1))
                b = int(m.group(2))
                if a > b:
                    a, b = b, a
                if a < 1:
                    await message.channel.send("❌ Range must start >= 1")
                    return True
                x = random.randint(a, b)
                await message.channel.send(f"{x}/{a}-{b}")
                return True
            await message.channel.send("❌ Invalid format. Use N or N-M")
            return True

        if lower.startswith('!chose'):
            body = content[len('!chose'):]
            if body.startswith(' '):
                body = body[1:]
            lines = [l for l in body.split('\n') if l.strip()]
            if not lines:
                await message.channel.send("❌ No options.")
                return True
            pick = random.choice(lines).strip()
            await message.channel.send(pick)
            return True

        if lower.startswith('!serverinfo'):
            if message.guild is None:
                await message.channel.send("❌ This command only works in a server.")
                return True
            try:
                embeds = await self._build_serverinfo_embeds(message.guild)
                for embed in embeds:
                    await message.channel.send(embed=embed)
            except discord.HTTPException as e:
                await message.channel.send(f"❌ HTTP {e.status}: {str(e.text)[:1900]}")
            except Exception as e:
                await message.channel.send(f"❌ {type(e).__name__}: {str(e)[:1900]}")
            return True

        if lower.startswith('!count'):
            rest = content[len('!count'):].strip()
            m = re.match(r'^(\d+)\s+(\d+)$', rest)
            if not m:
                await message.channel.send("❌ Invalid format. Use `!count N M`")
                return True

            start = int(m.group(1))
            end = int(m.group(2))

            if end < start:
                await message.channel.send("❌ End must be >= start")
                return True

            text = self._build_count_text(start, end)

            if len(text) > 4096:
                await message.channel.send("Too long")
                return True

            embed = discord.Embed(
                title=f"Count {start} → {end}",
                description=text,
                color=0x5865F2
            )
            embed.set_footer(text=f"Total numbers: {end - start + 1}")
            await message.channel.send(embed=embed)
            return True

        if lower.startswith('!math'):
            if not self._is_owner_or_admin(message.author, message.guild):
                await message.channel.send("❌ Only the server owner or admins can use this.")
                return True
            expression = content[len('!math'):].strip()
            if not expression:
                await message.channel.send("❌ No expression provided.")
                return True
            try:
                result = eval(expression)
                await message.channel.send(f"`{expression}` = `{result}`")
            except Exception as e:
                await message.channel.send(f"❌ {type(e).__name__}: {str(e)[:1900]}")
            return True

        return False
