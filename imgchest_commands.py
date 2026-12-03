import discord
from discord import app_commands
import aiohttp
from datetime import datetime

user_apis = {}


def is_nsfw_channel(channel) -> bool:
    if channel is None:
        return False
    if isinstance(channel, discord.Thread):
        parent = channel.parent
        return bool(parent and getattr(parent, "is_nsfw", lambda: False)())
    return bool(getattr(channel, "is_nsfw", lambda: False)())


class PrevButton(discord.ui.Button):
    def __init__(self):
        super().__init__(style=discord.ButtonStyle.primary, label="Previous", emoji="◀️")

    async def callback(self, interaction: discord.Interaction):
        view = self.view
        view.page -= 1
        view.update_buttons()
        await interaction.response.edit_message(embed=view.get_embed(), view=view)


class NextButton(discord.ui.Button):
    def __init__(self):
        super().__init__(style=discord.ButtonStyle.primary, label="Next", emoji="▶️")

    async def callback(self, interaction: discord.Interaction):
        view = self.view
        view.page += 1
        view.update_buttons()
        await interaction.response.edit_message(embed=view.get_embed(), view=view)


class ImageViewer(discord.ui.View):
    def __init__(self, images: list, post_link: str, post_title: str, post_id: str, page: int = 0):
        super().__init__(timeout=180)
        self.images = images
        self.post_link = post_link
        self.post_title = post_title
        self.post_id = post_id
        self.page = page
        self.update_buttons()

    def update_buttons(self):
        self.clear_items()
        if self.page > 0:
            self.add_item(PrevButton())
        if self.page < len(self.images) - 1:
            self.add_item(NextButton())
        self.add_item(discord.ui.Button(
            label="Open Post",
            style=discord.ButtonStyle.link,
            url=self.post_link,
            emoji="🔗"
        ))

    def get_embed(self):
        img = self.images[self.page]
        embed = discord.Embed(
            title=self.post_title,
            description=f"Image {self.page + 1}/{len(self.images)}",
            color=discord.Color.blue()
        )
        embed.set_image(url=img.get("link"))
        if img.get("description"):
            embed.add_field(name="Description", value=img["description"], inline=False)
        embed.add_field(name="Post ID", value=f"`{self.post_id}`", inline=True)
        embed.add_field(name="File ID", value=f"`{img.get('id', 'N/A')}`", inline=True)
        embed.add_field(name="Link", value=img.get("link", "N/A"), inline=False)
        return embed


class UploadModal(discord.ui.Modal, title="Upload Images to ImgChest"):
    def __init__(self, api_key: str, privacy: str = "hidden", nsfw: bool = True):
        super().__init__()
        self.api_key = api_key
        self.privacy = privacy
        self.nsfw = nsfw
        self.post_title = discord.ui.Label(
            text="Post Title",
            component=discord.ui.TextInput(
                custom_id="title",
                placeholder="Enter a title for your post",
                required=False,
                max_length=100
            )
        )
        self.pics1 = discord.ui.Label(
            text="Images (1-10)",
            component=discord.ui.FileUpload(
                custom_id="pics1",
                min_values=0,
                max_values=10,
                required=False
            )
        )
        self.pics2 = discord.ui.Label(
            text="More Images (11-20)",
            component=discord.ui.FileUpload(
                custom_id="pics2",
                min_values=0,
                max_values=10,
                required=False
            )
        )
        self.add_item(self.post_title)
        self.add_item(self.pics1)
        self.add_item(self.pics2)

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)

        files = list(self.pics1.component.values or []) + list(self.pics2.component.values or [])
        if not files:
            await interaction.followup.send("❌ No images were selected.", ephemeral=True)
            return
        if len(files) > 20:
            await interaction.followup.send("❌ You can upload a maximum of 20 images per request.", ephemeral=True)
            return

        url = "https://api.imgchest.com/v1/post"
        headers = {"Authorization": f"Bearer {self.api_key}"}
        form = aiohttp.FormData()
        title_value = self.post_title.component.value
        if title_value:
            form.add_field("title", title_value)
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
        post_link = f"https://imgchest.com/p/{post_id}"

        image_links = [img.get("link") for img in images if img.get("link")]

        embed = discord.Embed(
            title=post_title,
            color=discord.Color.blue()
        )

        embed.add_field(
            name="🆔 Post ID",
            value=f"`{post_id}`\n{post_link}",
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

        view = discord.ui.View()
        view.add_item(discord.ui.Button(
            label="Open Post",
            style=discord.ButtonStyle.link,
            url=post_link,
            emoji="🔗"
        ))
        view.add_item(DMButton(embed=embed, post_link=post_link))

        await interaction.followup.send(embed=embed, view=view, ephemeral=True)


class AddImagesModal(discord.ui.Modal, title="Add Images to ImgChest Post"):
    def __init__(self, api_key: str, post_id: str):
        super().__init__()
        self.api_key = api_key
        self.post_id = post_id
        self.pics1 = discord.ui.Label(
            text="Images (1-10)",
            component=discord.ui.FileUpload(
                custom_id="pics1",
                min_values=0,
                max_values=10,
                required=False
            )
        )
        self.pics2 = discord.ui.Label(
            text="More Images (11-20)",
            component=discord.ui.FileUpload(
                custom_id="pics2",
                min_values=0,
                max_values=10,
                required=False
            )
        )
        self.add_item(self.pics1)
        self.add_item(self.pics2)

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)

        files = list(self.pics1.component.values or []) + list(self.pics2.component.values or [])
        if not files:
            await interaction.followup.send("❌ No images were selected.", ephemeral=True)
            return
        if len(files) > 20:
            await interaction.followup.send("❌ You can add a maximum of 20 images per request.", ephemeral=True)
            return

        url = f"https://api.imgchest.com/v1/post/{self.post_id}/add"
        headers = {"Authorization": f"Bearer {self.api_key}"}
        form = aiohttp.FormData()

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
        post_title = post_data.get("title") or "Untitled"
        image_count = post_data.get("image_count", "N/A")
        post_link = f"https://imgchest.com/p/{self.post_id}"

        embed = discord.Embed(
            title=post_title,
            description=f"✅ Added {len(files)} image(s) successfully.",
            color=discord.Color.green()
        )
        embed.add_field(name="🆔 Post ID", value=f"`{self.post_id}`\n{post_link}", inline=False)
        embed.add_field(name="🖼️ Total Images", value=str(image_count), inline=True)

        view = discord.ui.View()
        view.add_item(discord.ui.Button(
            label="Open Post",
            style=discord.ButtonStyle.link,
            url=post_link,
            emoji="🔗"
        ))

        await interaction.followup.send(embed=embed, view=view, ephemeral=True)


class DMButton(discord.ui.Button):
    def __init__(self, embed: discord.Embed, post_link: str):
        super().__init__(
            style=discord.ButtonStyle.secondary,
            label="Send to DM",
            emoji="✉️"
        )
        self.embed_to_send = embed
        self.post_link = post_link

    async def callback(self, interaction: discord.Interaction):
        try:
            dm_view = discord.ui.View()
            dm_view.add_item(discord.ui.Button(
                label="Open Post",
                style=discord.ButtonStyle.link,
                url=self.post_link,
                emoji="🔗"
            ))
            await interaction.user.send(embed=self.embed_to_send, view=dm_view)
            await interaction.response.send_message("✅ Sent to your DMs.", ephemeral=True)
        except discord.Forbidden:
            await interaction.response.send_message("❌ I can't DM you. Please enable DMs from server members.", ephemeral=True)


class EditModal(discord.ui.Modal, title="Edit ImgChest Post"):
    def __init__(self, api_key: str, post_id: str, current: dict):
        super().__init__()
        self.api_key = api_key
        self.post_id = post_id
        self.title_input = discord.ui.Label(
            text="Post Title",
            component=discord.ui.TextInput(
                custom_id="edit_title",
                placeholder="Leave empty to keep current",
                required=False,
                max_length=100,
                default=current.get("title") or ""
            )
        )
        self.privacy_input = discord.ui.Label(
            text="Privacy (public / hidden / secret)",
            component=discord.ui.TextInput(
                custom_id="edit_privacy",
                placeholder="hidden",
                required=False,
                max_length=10,
                default=current.get("privacy", "hidden")
            )
        )
        self.nsfw_input = discord.ui.Label(
            text="NSFW (true / false)",
            component=discord.ui.TextInput(
                custom_id="edit_nsfw",
                placeholder="true",
                required=False,
                max_length=5,
                default="true" if current.get("nsfw") else "false"
            )
        )
        self.add_item(self.title_input)
        self.add_item(self.privacy_input)
        self.add_item(self.nsfw_input)

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)

        form = aiohttp.FormData()
        title_val = self.title_input.component.value
        privacy_val = self.privacy_input.component.value
        nsfw_val = self.nsfw_input.component.value

        if title_val:
            form.add_field("title", title_val)
        if privacy_val:
            form.add_field("privacy", privacy_val)
        if nsfw_val:
            form.add_field("nsfw", nsfw_val.lower())

        url = f"https://api.imgchest.com/v1/post/{self.post_id}"
        headers = {"Authorization": f"Bearer {self.api_key}"}

        async with aiohttp.ClientSession() as session:
            try:
                async with session.patch(url, headers=headers, data=form) as resp:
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
        post_title = post_data.get("title") or "Untitled"
        post_link = f"https://imgchest.com/p/{self.post_id}"

        embed = discord.Embed(
            title=post_title,
            color=discord.Color.green()
        )
        embed.add_field(name="🆔 Post ID", value=f"`{self.post_id}`\n{post_link}", inline=False)
        embed.add_field(name="🔒 Privacy", value=post_data.get("privacy", "N/A"), inline=True)
        embed.add_field(name="🔞 NSFW", value="Yes" if post_data.get("nsfw") else "No", inline=True)
        embed.add_field(name="🖼️ Images", value=str(post_data.get("image_count", "N/A")), inline=True)

        view = discord.ui.View()
        view.add_item(discord.ui.Button(
            label="Open Post",
            style=discord.ButtonStyle.link,
            url=post_link,
            emoji="🔗"
        ))

        await interaction.followup.send(embed=embed, view=view, ephemeral=True)


class FileDescriptionModal(discord.ui.Modal, title="Edit File Description"):
    def __init__(self, api_key: str, file_id: str, current: str = ""):
        super().__init__()
        self.api_key = api_key
        self.file_id = file_id
        self.desc_input = discord.ui.Label(
            text="Description",
            component=discord.ui.TextInput(
                custom_id="file_desc",
                placeholder="Enter a description for this file",
                required=False,
                max_length=1000,
                default=current or ""
            )
        )
        self.add_item(self.desc_input)

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)

        form = aiohttp.FormData()
        form.add_field("description", self.desc_input.component.value or "")

        url = f"https://api.imgchest.com/v1/file/{self.file_id}"
        headers = {"Authorization": f"Bearer {self.api_key}"}

        async with aiohttp.ClientSession() as session:
            try:
                async with session.patch(url, headers=headers, data=form) as resp:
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

        embed = discord.Embed(
            title="File Description Updated",
            color=discord.Color.green()
        )
        embed.add_field(name="🆔 File ID", value=f"`{self.file_id}`", inline=False)
        embed.add_field(name="📝 Description", value=self.desc_input.component.value or "*None*", inline=False)

        await interaction.followup.send(embed=embed, ephemeral=True)


class ImgChestCommands:
    def __init__(self, client: discord.Client, tree: app_commands.CommandTree):
        self.client = client
        self.tree = tree
        self.register_commands()

    def register_commands(self):
        imgchest_group = app_commands.Group(
            name="imgchest",
            description="ImgChest related commands",
            allowed_installs=app_commands.AppInstallationType(guild=True, user=True),
            allowed_contexts=app_commands.AppCommandContext(guild=True, dm_channel=True, private_channel=True)
        )

        post_group = app_commands.Group(
            name="post",
            description="ImgChest post commands",
            parent=imgchest_group,
            allowed_installs=app_commands.AppInstallationType(guild=True, user=True),
            allowed_contexts=app_commands.AppCommandContext(guild=True, dm_channel=True, private_channel=True)
        )

        file_group = app_commands.Group(
            name="file",
            description="ImgChest file commands",
            parent=imgchest_group,
            allowed_installs=app_commands.AppInstallationType(guild=True, user=True),
            allowed_contexts=app_commands.AppCommandContext(guild=True, dm_channel=True, private_channel=True)
        )

        @post_group.command(
            name="new",
            description="Upload images to ImgChest and get the links"
        )
        @app_commands.describe(
            api_key="Your ImgChest API Key",
            save_api="Save this API Key for future uploads",
            privacy="Post privacy",
            nsfw="Mark as NSFW (default true)"
        )
        @app_commands.choices(privacy=[
            app_commands.Choice(name="Hidden", value="hidden"),
            app_commands.Choice(name="Public", value="public"),
            app_commands.Choice(name="Secret", value="secret"),
        ])
        @app_commands.allowed_installs(guilds=True, users=True)
        @app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
        async def post_new(
            interaction: discord.Interaction,
            api_key: str = None,
            save_api: bool = False,
            privacy: str = "hidden",
            nsfw: bool = True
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
                privacy=privacy,
                nsfw=nsfw
            )
            await interaction.response.send_modal(modal)

        @post_group.command(name="view", description="View an ImgChest post")
        @app_commands.describe(
            post_id="The ID of the post to view",
            api_key="Your ImgChest API Key",
            save_api="Save this API Key for future uploads",
            preview="Show an interactive image viewer"
        )
        @app_commands.allowed_installs(guilds=True, users=True)
        @app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
        async def post_view(
            interaction: discord.Interaction,
            post_id: str,
            api_key: str = None,
            save_api: bool = False,
            preview: bool = False
        ):
            await interaction.response.defer(ephemeral=True)

            final_api = api_key or user_apis.get(interaction.user.id)

            if not final_api:
                await interaction.followup.send(
                    "❌ No API Key was provided and you don't have one saved.",
                    ephemeral=True
                )
                return

            if save_api and api_key:
                user_apis[interaction.user.id] = api_key

            url = f"https://api.imgchest.com/v1/post/{post_id}"
            headers = {"Authorization": f"Bearer {final_api}"}

            async with aiohttp.ClientSession() as session:
                try:
                    async with session.get(url, headers=headers) as resp:
                        if resp.status == 404:
                            await interaction.followup.send(
                                "ID wrong or private gallery",
                                ephemeral=True
                            )
                            return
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

            if data.get("message") == "Not Found!":
                await interaction.followup.send("ID wrong or private gallery", ephemeral=True)
                return

            post_data = data.get("data", {})
            post_id_val = post_data.get("id", "Unknown")
            post_title = post_data.get("title") or "Untitled"
            images = post_data.get("images", [])
            post_link = f"https://imgchest.com/p/{post_id_val}"
            post_nsfw = bool(post_data.get("nsfw"))

            image_links = [img.get("link") for img in images if img.get("link")]

            embed = discord.Embed(
                title=post_title,
                color=discord.Color.blue()
            )

            embed.add_field(
                name="🆔 Post ID",
                value=f"`{post_id_val}`\n{post_link}",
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

            view = discord.ui.View()
            view.add_item(discord.ui.Button(
                label="Open Post",
                style=discord.ButtonStyle.link,
                url=post_link,
                emoji="🔗"
            ))

            force_ephemeral = post_nsfw and not is_nsfw_channel(interaction.channel)

            if interaction.guild is not None and interaction.channel is not None and not force_ephemeral:
                content = f"Requested by {interaction.user.mention} (`{interaction.user.id}`)"
                if preview and images:
                    viewer = ImageViewer(images, post_link, post_title, post_id_val)
                    await interaction.channel.send(content=content, embed=viewer.get_embed(), view=viewer)
                else:
                    await interaction.channel.send(content=content, embed=embed, view=view)
                await interaction.followup.send("✅ Posted in the channel.", ephemeral=True)
            else:
                if preview and images:
                    viewer = ImageViewer(images, post_link, post_title, post_id_val)
                    await interaction.followup.send(
                        embed=viewer.get_embed(),
                        view=viewer,
                        ephemeral=True
                    )
                else:
                    await interaction.followup.send(
                        embed=embed,
                        view=view,
                        ephemeral=True
                    )

        @post_group.command(name="edit", description="Edit an ImgChest post you created")
        @app_commands.describe(
            post_id="The ID of the post to edit",
            api_key="Your ImgChest API Key",
            save_api="Save this API Key for future uploads"
        )
        @app_commands.allowed_installs(guilds=True, users=True)
        @app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
        async def post_edit(
            interaction: discord.Interaction,
            post_id: str,
            api_key: str = None,
            save_api: bool = False
        ):
            await interaction.response.defer(ephemeral=True)

            final_api = api_key or user_apis.get(interaction.user.id)

            if not final_api:
                await interaction.followup.send(
                    "❌ No API Key was provided and you don't have one saved.",
                    ephemeral=True
                )
                return

            if save_api and api_key:
                user_apis[interaction.user.id] = api_key

            url = f"https://api.imgchest.com/v1/post/{post_id}"
            headers = {"Authorization": f"Bearer {final_api}"}

            async with aiohttp.ClientSession() as session:
                try:
                    async with session.get(url, headers=headers) as resp:
                        if resp.status == 404:
                            await interaction.followup.send("ID wrong or private gallery", ephemeral=True)
                            return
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

            if data.get("message") == "Not Found!":
                await interaction.followup.send("ID wrong or private gallery", ephemeral=True)
                return

            post_data = data.get("data", {})
            modal = EditModal(api_key=final_api, post_id=post_id, current=post_data)
            await interaction.response.send_modal(modal)

        @post_group.command(name="add", description="Add images to an existing ImgChest post")
        @app_commands.describe(
            post_id="The ID of the post to add images to",
            api_key="Your ImgChest API Key",
            save_api="Save this API Key for future uploads"
        )
        @app_commands.allowed_installs(guilds=True, users=True)
        @app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
        async def post_add(
            interaction: discord.Interaction,
            post_id: str,
            api_key: str = None,
            save_api: bool = False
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

            modal = AddImagesModal(api_key=final_api, post_id=post_id)
            await interaction.response.send_modal(modal)

        @post_group.command(name="delete", description="Delete an ImgChest post")
        @app_commands.describe(
            delete_url="The delete URL of the post",
            post_id="The ID of the post (requires API Key)",
            api_key="Your ImgChest API Key",
            save_api="Save this API Key for future uploads"
        )
        @app_commands.allowed_installs(guilds=True, users=True)
        @app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
        async def post_delete(
            interaction: discord.Interaction,
            delete_url: str = None,
            post_id: str = None,
            api_key: str = None,
            save_api: bool = False
        ):
            await interaction.response.defer(ephemeral=True)

            if not delete_url and not post_id:
                await interaction.followup.send(
                    "❌ You must provide either a `delete_url` or a `post_id`.",
                    ephemeral=True
                )
                return

            final_api = api_key or user_apis.get(interaction.user.id)

            if save_api and api_key:
                user_apis[interaction.user.id] = api_key

            target_url = delete_url

            if not target_url:
                if not final_api:
                    await interaction.followup.send(
                        "❌ To delete by ID you need an API Key.",
                        ephemeral=True
                    )
                    return

                view_url = f"https://api.imgchest.com/v1/post/{post_id}"
                headers = {"Authorization": f"Bearer {final_api}"}

                async with aiohttp.ClientSession() as session:
                    try:
                        async with session.get(view_url, headers=headers) as resp:
                            if resp.status == 404:
                                await interaction.followup.send("ID wrong or private gallery", ephemeral=True)
                                return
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

                if data.get("message") == "Not Found!":
                    await interaction.followup.send("ID wrong or private gallery", ephemeral=True)
                    return

                target_url = data.get("data", {}).get("delete_url")
                if not target_url:
                    await interaction.followup.send(
                        "❌ Could not retrieve the delete URL. The post may be private or you don't own it.",
                        ephemeral=True
                    )
                    return

            async with aiohttp.ClientSession() as session:
                try:
                    async with session.delete(target_url) as resp:
                        if resp.status not in (200, 204):
                            error_text = await resp.text()
                            await interaction.followup.send(
                                f"❌ Failed to delete ({resp.status}): {error_text[:500]}",
                                ephemeral=True
                            )
                            return
                except Exception as e:
                    await interaction.followup.send(f"❌ Connection error: {str(e)}", ephemeral=True)
                    return

            await interaction.followup.send("✅ Post deleted successfully.", ephemeral=True)

        @file_group.command(name="info", description="Get information about a specific file")
        @app_commands.describe(
            file_id="The ID of the file",
            api_key="Your ImgChest API Key",
            save_api="Save this API Key for future uploads"
        )
        @app_commands.allowed_installs(guilds=True, users=True)
        @app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
        async def file_info(
            interaction: discord.Interaction,
            file_id: str,
            api_key: str = None,
            save_api: bool = False
        ):
            await interaction.response.defer(ephemeral=True)

            final_api = api_key or user_apis.get(interaction.user.id)

            if not final_api:
                await interaction.followup.send(
                    "❌ No API Key was provided and you don't have one saved.",
                    ephemeral=True
                )
                return

            if save_api and api_key:
                user_apis[interaction.user.id] = api_key

            url = f"https://api.imgchest.com/v1/file/{file_id}"
            headers = {"Authorization": f"Bearer {final_api}"}

            async with aiohttp.ClientSession() as session:
                try:
                    async with session.get(url, headers=headers) as resp:
                        if resp.status == 404:
                            await interaction.followup.send("File not found", ephemeral=True)
                            return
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

            file_data = data.get("data", {})
            file_nsfw = bool(file_data.get("nsfw"))
            force_ephemeral = file_nsfw and not is_nsfw_channel(interaction.channel)

            embed = discord.Embed(
                title="File Information",
                color=discord.Color.blue()
            )
            embed.set_thumbnail(url=file_data.get("link"))
            embed.add_field(name="🆔 File ID", value=f"`{file_data.get('id', 'N/A')}`", inline=False)
            embed.add_field(name="📝 Description", value=file_data.get("description") or "*None*", inline=False)
            embed.add_field(name="🔗 Link", value=file_data.get("link", "N/A"), inline=False)
            embed.add_field(name="📍 Position", value=str(file_data.get("position", "N/A")), inline=True)

            created_raw = file_data.get("created")
            created_str = "Unknown"
            if created_raw:
                try:
                    dt = datetime.fromisoformat(created_raw.replace("Z", "+00:00"))
                    created_str = dt.strftime("%Y-%m-%d %H:%M:%S UTC")
                except:
                    created_str = str(created_raw)
            embed.add_field(name="📅 Created", value=created_str, inline=True)

            if interaction.guild is not None and interaction.channel is not None and not force_ephemeral:
                content = f"Requested by {interaction.user.mention} (`{interaction.user.id}`)"
                await interaction.channel.send(content=content, embed=embed)
                await interaction.followup.send("✅ Posted in the channel.", ephemeral=True)
            else:
                await interaction.followup.send(embed=embed, ephemeral=True)

        @file_group.command(name="description", description="Update the description of a file")
        @app_commands.describe(
            file_id="The ID of the file",
            api_key="Your ImgChest API Key",
            save_api="Save this API Key for future uploads"
        )
        @app_commands.allowed_installs(guilds=True, users=True)
        @app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
        async def file_description(
            interaction: discord.Interaction,
            file_id: str,
            api_key: str = None,
            save_api: bool = False
        ):
            await interaction.response.defer(ephemeral=True)

            final_api = api_key or user_apis.get(interaction.user.id)

            if not final_api:
                await interaction.followup.send(
                    "❌ No API Key was provided and you don't have one saved.",
                    ephemeral=True
                )
                return

            if save_api and api_key:
                user_apis[interaction.user.id] = api_key

            url = f"https://api.imgchest.com/v1/file/{file_id}"
            headers = {"Authorization": f"Bearer {final_api}"}

            async with aiohttp.ClientSession() as session:
                try:
                    async with session.get(url, headers=headers) as resp:
                        if resp.status == 404:
                            await interaction.followup.send("File not found", ephemeral=True)
                            return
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

            file_data = data.get("data", {})
            modal = FileDescriptionModal(
                api_key=final_api,
                file_id=file_id,
                current=file_data.get("description") or ""
            )
            await interaction.response.send_modal(modal)

        @file_group.command(name="delete", description="Delete a file")
        @app_commands.describe(
            file_id="The ID of the file to delete",
            api_key="Your ImgChest API Key",
            save_api="Save this API Key for future uploads"
        )
        @app_commands.allowed_installs(guilds=True, users=True)
        @app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
        async def file_delete(
            interaction: discord.Interaction,
            file_id: str,
            api_key: str = None,
            save_api: bool = False
        ):
            await interaction.response.defer(ephemeral=True)

            final_api = api_key or user_apis.get(interaction.user.id)

            if not final_api:
                await interaction.followup.send(
                    "❌ No API Key was provided and you don't have one saved.",
                    ephemeral=True
                )
                return

            if save_api and api_key:
                user_apis[interaction.user.id] = api_key

            url = f"https://api.imgchest.com/v1/file/{file_id}"
            headers = {"Authorization": f"Bearer {final_api}"}

            async with aiohttp.ClientSession() as session:
                try:
                    async with session.delete(url, headers=headers) as resp:
                        if resp.status not in (200, 204):
                            error_text = await resp.text()
                            await interaction.followup.send(
                                f"❌ Failed to delete ({resp.status}): {error_text[:500]}",
                                ephemeral=True
                            )
                            return
                except Exception as e:
                    await interaction.followup.send(f"❌ Connection error: {str(e)}", ephemeral=True)
                    return

            embed = discord.Embed(
                title="File Deleted",
                description=f"✅ File `{file_id}` deleted successfully.",
                color=discord.Color.green()
            )
            await interaction.followup.send(embed=embed, ephemeral=True)

        self.tree.add_command(imgchest_group)
