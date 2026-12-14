import sys
import threading
import time
import asyncio
import discord
from discord import app_commands
from flask import Flask, redirect
from list_cmd import CreateList
from json_cmd import JsonCommands
from admin_cmd import Actions, ChannelCommands, RoleCommands, AdminCommands, DynamicRoleButton
from misc_cmd import MiscCommands, SpanishTranslator
from imgchest_commands import ImgChestCommands
from minigames.dice_game import DiceGame
from minigames.tictactoe import TicTacToeCommands
from minigames.hi_lo import HiLoCommands
from welcome_system import WelcomeSystem

if len(sys.argv) < 2:
    print("Usage: python bot.py <TOKEN> [--users ID1,ID2,...]")
    sys.exit(1)

TOKEN = sys.argv[1]

CODE_LEVEL_USERS = set()
for i, arg in enumerate(sys.argv):
    if arg == "--users" and i + 1 < len(sys.argv):
        for uid in sys.argv[i + 1].split(","):
            uid = uid.strip()
            if uid:
                CODE_LEVEL_USERS.add(int(uid))

app = Flask(__name__)

@app.route('/', defaults={'path': ''})
@app.route('/<path:path>')
def catch_all(path):
    if path == '':
        return "True"
    return redirect('/')


def run_flask():
    port = int(10000)
    app.run(host="0.0.0.0", port=port, use_reloader=False)


intents = discord.Intents.default()
intents.message_content = True
intents.guilds = True
intents.members = True

client = discord.Client(intents=intents)
tree = app_commands.CommandTree(client)

ALLOWED_IDS = set()
ALLOWED_LOCK = asyncio.Lock()
RATE_LIMITED = False

create_list = CreateList(client, tree)
create_list.create_list()

json_cmd = JsonCommands(client, tree)

actions = Actions(client)
admin_cmd = AdminCommands(tree, actions)
channel_cmd = ChannelCommands(tree, actions)
role_cmd = RoleCommands(tree, actions)
imgchest_cmd = ImgChestCommands(client, tree)
misc_cmd = MiscCommands(client, tree)
dice_game = DiceGame(client, tree)
ttt_cmd = TicTacToeCommands(client, tree)
hilo_cmd = HiLoCommands(client, tree)

welcome_system = WelcomeSystem(client, welcome_channel_id=None)


async def handle_429():
    global RATE_LIMITED
    RATE_LIMITED = True
    await client.close()


async def refresh_allowed_ids():
    global ALLOWED_IDS
    async with ALLOWED_LOCK:
        try:
            info = await client.application_info()
        except discord.HTTPException as e:
            if e.status == 429:
                await handle_429()
                return
            raise
        ids = set(CODE_LEVEL_USERS)
        if info.owner:
            ids.add(info.owner.id)
        if info.team:
            for member in info.team.members:
                ids.add(member.id)
        ALLOWED_IDS = ids


async def allowed_ids_refresher():
    while True:
        await asyncio.sleep(300)
        if RATE_LIMITED:
            return
        try:
            await refresh_allowed_ids()
        except Exception:
            pass


def is_allowed(user_id):
    return user_id in ALLOWED_IDS


@tree.interaction_check
async def check_allowed(interaction: discord.Interaction):
    if not is_allowed(interaction.user.id):
        return False
    return True


@client.event
async def on_message(message: discord.Message):
    if message.author == client.user:
        return
    if not is_allowed(message.author.id):
        return
    try:
        if message.content and message.content.startswith('!'):
            stripped = message.content.strip()
            rest = stripped[1:].strip()
            low = rest.lower()
            if low.startswith('adduser'):
                parts = rest[len('adduser'):].strip()
                added = []
                for uid in parts.split(","):
                    uid = uid.strip()
                    if uid.isdigit():
                        CODE_LEVEL_USERS.add(int(uid))
                        added.append(uid)
                if added:
                    await refresh_allowed_ids()
                return
        if message.guild is not None and message.content:
            bl_level = actions.check_blacklist(message)
            if bl_level is not None:
                await actions.apply_blacklist_action(message, bl_level)
                return
        if await admin_cmd.handle_message(message):
            return
        if message.content and message.content.startswith('!'):
            stripped = message.content.strip()
            rest = stripped[1:].strip()
            low = rest.lower()
            if low.startswith('channel'):
                if await channel_cmd.handle_message(message, rest[len('channel'):].strip()):
                    return
            if low.startswith('role'):
                if await role_cmd.handle_message(message, rest[len('role'):].strip()):
                    return
        if await misc_cmd.handle_message(message):
            return
        if await create_list.handle_message(message):
            return
        if await json_cmd.handle_message(message):
            return
        if await dice_game.handle_message(message):
            return
        if await ttt_cmd.handle_message(message):
            return
        if await hilo_cmd.handle_message(message):
            return
    except discord.HTTPException as e:
        if e.status == 429:
            await handle_429()


@client.event
async def on_member_join(member: discord.Member):
    try:
        await welcome_system.on_member_join(member)
    except discord.HTTPException as e:
        if e.status == 429:
            await handle_429()


@client.event
async def on_member_remove(member: discord.Member):
    try:
        await welcome_system.on_member_remove(member)
    except discord.HTTPException as e:
        if e.status == 429:
            await handle_429()


@client.event
async def on_ready():
    global ALLOWED_IDS, RATE_LIMITED
    RATE_LIMITED = False
    ALLOWED_IDS = set()
    await refresh_allowed_ids()
    client.loop.create_task(allowed_ids_refresher())
    client.add_dynamic_items(DynamicRoleButton)
    await tree.set_translator(SpanishTranslator())
    await tree.sync()
    for guild in client.guilds:
        await welcome_system.cache_guild_invites(guild)
    print(f"Logged in as {client.user}")


def main():
    while True:
        try:
            client.run(TOKEN)
        except Exception as e:
            print(f"Error: {e}")
        if RATE_LIMITED:
            print("Rate limited. Sleeping 3600s...")
            time.sleep(3600)
        else:
            time.sleep(5)


threading.Thread(target=run_flask, daemon=True).start()
main()
