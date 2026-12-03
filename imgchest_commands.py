import discord
from discord import app_commands
import aiohttp
from datetime import datetime

user_apis = {}

class UploadModal(discord.ui.Modal, title="Upload Images to ImgChest"):
    def __init__(self, api_key: str, title: str = None, privacy: str = "hidden", nsfw: bool = False):
        super().__init__()
        self.api_key = api_key
        self.post_title = title
        self.privacy = privacy
        self.nsfw = nsfw
        self.pics = discord.ui.Label(
            text="Images (up to 10)",
            component=discord.ui.FileUpload(
                custom_id="pics",
                min_values=1,
                max_values=10,
                required=True
            )
        )
        self.add_item(self.pics)

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)

        files = self.pics.component.values
        if not files:
            await interaction.followup.send("❌ No images were selected.", ephemeral=True)
            return

        url = "https://api.imgchest.com/v1/post"
        headers = {"Authorization": f"Bearer {self.api_key}"}
        form = aiohttp.FormData()
        if self.post_title:
            form.add_field("title", self.post_title)
        form.add_field("privacy", self.privacy)
        form.add_field("nsfw", "true" if self.nsfw else "false")

        for attachment in files:
            file_bytes = await attachment.read()
            form.add_field(
                "images[]",
                file_bytes,
                filename=attachment.filename,
                content_type=attachment.content_type or "application/octet-stream"
            )

        async with aiohttp.ClientSession() as session:
            try:
                async with session.post(url, headers=headers, data=form) as resp:
                    if resp.status != 200:
                        error_text = await resp.text()
                        await interaction.followup.send(
                            f"❌ API error ({resp.status}): {error_text[:500]}",
                            ephemeral=True
                        )
                        return
                    data = await resp.json()
            except Exception as e:
                await interaction.followup.send(f"❌ Connection error: {str(e)}", ephemeral=True)
                return

        post_data = data.get("data", {})
        post_id = post_data.get("id", "Unknown")
        post_title = post_data.get("title") or "Untitled"
        delete_url = post_data.get("delete_url", "Not available")
        images = post_data.get("images", [])

        image_links = [img.get("link") for img in images if img.get("link")]

        embed = discord.Embed(
            title=post_title,
            color=discord.Color.blue()
        )

        embed.add_field(
            name="🆔 Post ID",
            value=f"`{post_id}`",
            inline=False
        )

        links_text = "\n".join(image_links) if image_links else "No links found."
        if len(links_text) > 1000:
            links_text = links_text[:1000] + "... (truncated)"

        embed.add_field(
            name="🖼️ Image Links",
            value=links_text,
            inline=False
        )

        delete_text = (
            f"{delete_url}\n\n"
            "⚠️ **Delete URL can be used by any person, don't share this link** ⚠️"
        )
        embed.add_field(
            name="🗑️ Delete URL",
            value=delete_text,
            inline=False
        )

        created_raw = post_data.get("created")
        created_str = "Unknown"
        if created_raw:
            try:
                dt = datetime.fromisoformat(created_raw.replace("Z", "+00:00"))
                created_str = dt.strftime("%Y-%m-%d %H:%M:%S UTC")
            except:
                created_str = str(created_raw)

        footer_text = (
            f"Privacy: {post_data.get('privacy', 'N/A')} | "
            f"Images: {post_data.get('image_count', len(image_links))} | "
            f"Created: {created_str}"
        )

        embed.set_footer(text=footer_text)

        await interaction.followup.send(embed=embed, ephemeral=True)


class ImgChestCommands:
    def __init__(self, client: discord.Client, tree: app_commands.CommandTree):
        self.client = client
        self.tree = tree
        self.register_commands()

    def register_commands(self):
        imgchest_group = app_commands.Group(name="imgchest", description="ImgChest related commands")

        @imgchest_group.command(name="newpost", description="Upload images to ImgChest and get the links")
        @app_commands.describe(
            api_key="Your ImgChest API Key",
            save_api="Save this API Key for future uploads",
            title="Post title",
            privacy="Post privacy",
            nsfw="Mark as NSFW"
        )
        @app_commands.choices(privacy=[
            app_commands.Choice(name="Hidden", value="hidden"),
            app_commands.Choice(name="Public", value="public"),
            app_commands.Choice(name="Secret", value="secret"),
        ])
        async def newpost(
            interaction: discord.Interaction,
            api_key: str = None,
            save_api: bool = False,
            title: str = None,
            privacy: str = "hidden",
            nsfw: bool = False
        ):
            final_api = api_key or user_apis.get(interaction.user.id)

            if not final_api:
                await interaction.response.send_message(
                    "❌ No API Key was provided and you don't have one saved.",
                    ephemeral=True
                )
                return

            if save_api and api_key:
                user_apis[interaction.user.id] = api_key

            modal = UploadModal(
                api_key=final_api,
                title=title,
                privacy=privacy,
                nsfw=nsfw
            )
            await interaction.response.send_modal(modal)

        self.tree.add_command(imgchest_group)
