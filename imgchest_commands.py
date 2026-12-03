import discord
from discord import app_commands
import aiohttp
from datetime import datetime

user_apis = {}

class ImgChestCommands:
    def __init__(self, client: discord.Client, tree: app_commands.CommandTree):
        self.client = client
        self.tree = tree
        self.register_commands()

    def register_commands(self):
        @self.tree.command(name="imgchest", description="Upload images to ImgChest and get the links")
        @app_commands.describe(
            multimedia="The image you want to upload",
            api_key="Your ImgChest API Key",
            guardar_api="Save this API Key for future uploads",
            titulo="Post title",
            privacidad="Post privacy",
            nsfw="Mark as NSFW"
        )
        @app_commands.choices(privacidad=[
            app_commands.Choice(name="Hidden", value="hidden"),
            app_commands.Choice(name="Public", value="public"),
            app_commands.Choice(name="Secret", value="secret"),
        ])
        async def imgchest_cmd(
            interaction: discord.Interaction,
            multimedia: discord.Attachment,
            api_key: str = None,
            guardar_api: bool = False,
            titulo: str = None,
            privacidad: str = "hidden",
            nsfw: bool = False
        ):
            await interaction.response.defer(ephemeral=True)

            final_api = api_key or user_apis.get(interaction.user.id)

            if not final_api:
                await interaction.followup.send(
                    "❌ No API Key was provided and you don't have one saved.",
                    ephemeral=True
                )
                return

            if guardar_api and api_key:
                user_apis[interaction.user.id] = api_key

            url = "https://api.imgchest.com/v1/post"
            headers = {"Authorization": f"Bearer {final_api}"}
            file_bytes = await multimedia.read()
            form = aiohttp.FormData()
            if titulo:
                form.add_field("title", titulo)
            form.add_field("privacy", privacidad)
            form.add_field("nsfw", "true" if nsfw else "false")
            form.add_field(
                "images[]",
                file_bytes,
                filename=multimedia.filename,
                content_type=multimedia.content_type or "application/octet-stream"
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

            if guardar_api:
                footer_text += " | API saved ✅"

            embed.set_footer(text=footer_text)

            await interaction.followup.send(embed=embed, ephemeral=True)
