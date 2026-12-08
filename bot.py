import sys
import threading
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
    print("Usage: python bot.py <TOKEN>")
    sys.exit(1)

TOKEN = sys.argv[1]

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


@client.event
async def on_message(message: discord.Message):
    if message.author == client.user:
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


@client.event
async def on_member_join(member: discord.Member):
    # Comment the next line if you wants turn of welcome system
    await welcome_system.on_member_join(member)


@client.event
async def on_member_remove(member: discord.Member):
    # Comment the next line if you wants turn of welcome system
    await welcome_system.on_member_remove(member)


@client.event
async def on_ready():
    client.add_dynamic_items(DynamicRoleButton)
    await tree.set_translator(SpanishTranslator())
    await tree.sync()
    for guild in client.guilds:
        await welcome_system.cache_guild_invites(guild)
    print(f"Logged in as {client.user}")


threading.Thread(target=run_flask, daemon=True).start()
client.run(TOKEN)
