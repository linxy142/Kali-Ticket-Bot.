import discord
from discord.ext import commands
from discord import app_commands, utils
import os
import asyncio
import json
from datetime import datetime
from dotenv import load_dotenv

# Load environment variables from .env file
load_dotenv()

# ==============================================================================
# CONFIGURATION
# ==============================================================================
TOKEN = os.getenv("TOKEN")
SUPPORT_ROLE_IDS_STR = os.getenv("SUPPORT_ROLE_IDS", "1477784327956856957,1477784326656622652,1477784325360717896")
SUPPORT_ROLE_IDS = [int(x.strip()) for x in SUPPORT_ROLE_IDS_STR.split(",") if x.strip().isdigit()]
TICKET_CATEGORY_NAME = os.getenv("TICKET_CATEGORY_NAME", "Tickets")
LOGS_CATEGORY_NAME = os.getenv("LOGS_CATEGORY_NAME", "Ticket-Logs")
TICKET_PANEL_CHANNEL_ID = int(os.getenv("TICKET_PANEL_CHANNEL_ID", "0"))

# Store Colors
EMBED_COLOR_PRIMARY = 0x5865F2      # Blurple - main
EMBED_COLOR_SUCCESS = 0x57F287      # Green - success
EMBED_COLOR_WARNING = 0xFEE75C      # Yellow - warning
EMBED_COLOR_DANGER = 0xED4245       # Red - danger/close
EMBED_COLOR_CLAIMED = 0xF1C40F      # Gold - claimed
EMBED_COLOR_LOG = 0x2B2D31          # Dark - logs
EMBED_COLOR_STORE = 0x00A2FF        # Blue - Kali Store theme

# ==============================================================================
# BOT SETUP
# ==============================================================================
class TicketBot(commands.Bot):
    def __init__(self):
        super().__init__(
            command_prefix="!",
            intents=discord.Intents.all(),
            help_command=None
        )

    async def setup_hook(self):
        self.add_view(TicketLauncherView())
        self.add_view(TicketControlsView())
        self.add_view(CloseConfirmView())
        await self.tree.sync()
        print(f"OK: Logged in as {self.user} (ID: {self.user.id})")
        print(f"OK: Bot is ready and commands are synced!")
        print(f"----------------------------------------")


bot = TicketBot()

# ==============================================================================
# UTILITY FUNCTIONS
# ==============================================================================

async def get_or_create_category(guild, name):
    """Get a category by name, or create it if it doesn't exist."""
    category = utils.get(guild.categories, name=name)
    if not category:
        category = await guild.create_category(name)
    return category

async def generate_transcript(channel):
    """Generate a simple text transcript of the ticket channel."""
    messages = []
    async for message in channel.history(limit=500, oldest_first=True):
        timestamp = message.created_at.strftime("%Y-%m-%d %H:%M:%S")
        content = message.content or ""
        embeds_text = ""
        if message.embeds:
            for embed in message.embeds:
                if embed.title:
                    embeds_text += f" [Embed: {embed.title}]"
                if embed.description:
                    embeds_text += f" {embed.description[:100]}"
        attachments_text = ""
        if message.attachments:
            attachments_text = " [Attachments: " + ", ".join([a.filename for a in message.attachments]) + "]"
        
        line = f"[{timestamp}] {message.author.display_name}: {content}{embeds_text}{attachments_text}"
        messages.append(line)
    
    return "\n".join(messages)

# ==============================================================================
# VIEWS (INTERACTIVE UI)
# ==============================================================================

# Global sets for concurrency control
processing_users = set()
processing_actions = set()

class TicketLauncherView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.select(
        placeholder="Select Ticket Type",
        custom_id="ticket_launcher_select",
        options=[
            discord.SelectOption(
                label="Support", 
                value="support", 
                description="Technical assistance and inquiries", 
                emoji="✉️"
            ),
            discord.SelectOption(
                label="Buy Script", 
                value="buy-script", 
                description="Purchase FiveM scripts or files", 
                emoji="🛒"
            ),
            discord.SelectOption(
                label="Custom Script", 
                value="custom-script", 
                description="Request a custom developed script", 
                emoji="⚡"
            ),
            discord.SelectOption(
                label="Product Issue", 
                value="product-issue", 
                description="Support for a purchased product", 
                emoji="🔧"
            ),
        ]
    )
    async def select_callback(self, interaction: discord.Interaction, select: discord.ui.Select):
        user_id = interaction.user.id
        
        # Defer immediately to give us more time (up to 15 mins)
        await interaction.response.defer(ephemeral=True)
        
        if user_id in processing_users:
            await interaction.followup.send(
                "⚠️ Please wait, your previous request is being processed...", 
                ephemeral=True
            )
            return

        processing_users.add(user_id)
        
        try:
            topic = select.values[0]
            # ... labels ...
            topic_labels = {
                "support": "Support",
                "buy-script": "Buy Script",
                "custom-script": "Custom Script",
                "product-issue": "Product Issue"
            }
            
            # Fetch channels...
            all_channels = await interaction.guild.fetch_channels()
            text_channels = [c for c in all_channels if isinstance(c, discord.TextChannel)]

            existing_channel = None
            for channel in text_channels:
                if channel.topic and channel.topic.startswith(str(user_id)):
                    tickets_cat = utils.get(interaction.guild.categories, name=TICKET_CATEGORY_NAME)
                    if tickets_cat and channel.category_id == tickets_cat.id:
                        existing_channel = channel
                        break
            
            if existing_channel:
                await interaction.followup.send(
                    f"⚠️ You already have an open ticket: {existing_channel.mention}", 
                    ephemeral=True
                )
                return

            # Create Tickets Category if not exists
            category = await get_or_create_category(interaction.guild, TICKET_CATEGORY_NAME)

            # Set Permissions
            overwrites = {
                interaction.guild.default_role: discord.PermissionOverwrite(read_messages=False),
                interaction.user: discord.PermissionOverwrite(
                    read_messages=True, send_messages=True, 
                    attach_files=True, embed_links=True
                ),
                interaction.guild.me: discord.PermissionOverwrite(
                    read_messages=True, send_messages=True, 
                    manage_channels=True, manage_messages=True
                )
            }
            
            # Add support roles
            for role_id in SUPPORT_ROLE_IDS:
                role = interaction.guild.get_role(role_id)
                if role:
                    overwrites[role] = discord.PermissionOverwrite(
                        read_messages=True, send_messages=True, 
                        manage_messages=True
                    )

            # Ticket Numbering
            existing_ticket_nums = []
            for c in text_channels:
                if c.name.startswith("ticket-") or c.name.startswith("closed-"):
                    parts = c.name.split("-")
                    if len(parts) >= 2 and parts[1].isdigit():
                        existing_ticket_nums.append(int(parts[1]))
            
            next_ticket_num = max(existing_ticket_nums) + 1 if existing_ticket_nums else 1
            channel_name = f"ticket-{next_ticket_num:04d}-{topic}"
            
            try:
                channel = await interaction.guild.create_text_channel(
                    name=channel_name,
                    category=category,
                    overwrites=overwrites,
                    topic=f"{interaction.user.id} | {topic}"
                )
            except Exception as e:
                await interaction.followup.send(
                    f"❌ Error creating ticket: {e}", 
                    ephemeral=True
                )
                return

            # ... rest of message ...
            # Ticket Embed
            embed = discord.Embed(
                title=f"Ticket #{next_ticket_num:04d} | {topic_labels.get(topic, topic)}",
                description=(
                    f"Hello {interaction.user.mention}! 👋\n\n"
                    f"Thank you for contacting us.\n"
                    f"A staff member will be with you shortly.\n"
                    f"Please describe your request in detail.\n\n"
                    f"━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
                ),
                color=EMBED_COLOR_PRIMARY,
                timestamp=datetime.now()
            )
            embed.set_thumbnail(url=interaction.user.display_avatar.url)
            embed.add_field(name="📌 Type", value=topic_labels.get(topic, topic), inline=True)
            embed.add_field(name="👤 Owner", value=interaction.user.mention, inline=True)
            embed.add_field(name="📅 Opened At", value=f"<t:{int(datetime.now().timestamp())}:F>", inline=False)
            embed.set_footer(text="Ticket System")

            mention_text = f"{interaction.user.mention}"
            for role_id in SUPPORT_ROLE_IDS:
                role = interaction.guild.get_role(role_id)
                if role:
                    mention_text += f" | {role.mention}"

            await channel.send(
                content=mention_text, 
                embed=embed, 
                view=TicketControlsView()
            )
            
            await interaction.followup.send(
                f"✅ Ticket created successfully: {channel.mention}", 
                ephemeral=True
            )
            
        finally:
            processing_users.discard(user_id)


class TicketControlsView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(
        label="استلام | Claim", 
        style=discord.ButtonStyle.success, 
        custom_id="ticket_claim", 
        emoji="🙋‍♂️"
    )
    async def claim_callback(self, interaction: discord.Interaction, button: discord.ui.Button):
        is_staff = any(role.id in SUPPORT_ROLE_IDS for role in interaction.user.roles)
        if not is_staff and not interaction.user.guild_permissions.administrator:
            await interaction.response.send_message("❌ ليس لديك صلاحية لاستلام هذه التذكرة!", ephemeral=True)
            return

        claim_key = f"claim_{interaction.channel.id}"
        if claim_key in processing_actions:
            await interaction.response.defer()
            return
        
        processing_actions.add(claim_key)
        try:
            message = await interaction.channel.fetch_message(interaction.message.id)
            embed = message.embeds[0]
            
            if embed.footer.text and "مستلمة بواسطة" in embed.footer.text:
                await interaction.response.send_message(
                    "❌ التذكرة مستلمة بالفعل!", 
                    ephemeral=True
                )
                return
            
            embed.color = EMBED_COLOR_CLAIMED
            embed.set_footer(text=f"مستلمة بواسطة {interaction.user.display_name}")
            embed.add_field(name="🙋 المستلم", value=interaction.user.mention, inline=False)
            
            button.disabled = True
            button.label = "تم الاستلام | Claimed"
            button.style = discord.ButtonStyle.secondary
            
            await message.edit(embed=embed, view=self)
            await interaction.channel.send(
                f"✅ **{interaction.user.mention}** قام باستلام التذكرة."
            )
            
            if not interaction.response.is_done():
                await interaction.response.defer()
                
        except Exception as e:
            print(f"Error in claim_callback: {e}")
        finally:
            processing_actions.discard(claim_key)

    @discord.ui.button(
        label="إغلاق | Close", 
        style=discord.ButtonStyle.danger, 
        custom_id="ticket_close", 
        emoji="🔒"
    )
    async def close_callback(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_message(
            "⚠️ هل أنت متأكد من إغلاق التذكرة؟\nسيتم حفظ المحادثة في سجل التذاكر.", 
            view=CloseConfirmView(), 
            ephemeral=True
        )

    @discord.ui.button(
        label="استدعاء | Notify", 
        style=discord.ButtonStyle.primary, 
        custom_id="ticket_notify", 
        emoji="🔔"
    )
    async def notify_callback(self, interaction: discord.Interaction, button: discord.ui.Button):
        mentions = []
        for role_id in SUPPORT_ROLE_IDS:
            role = interaction.guild.get_role(role_id)
            if role:
                mentions.append(role.mention)
                
        role_mention = " ".join(mentions) if mentions else "Staff"
        await interaction.channel.send(
            f"🔔 {interaction.user.mention} يطلب المساعدة! {role_mention}"
        )
        await interaction.response.defer()
        
    @discord.ui.button(
        label="إدارة | Manage", 
        style=discord.ButtonStyle.secondary, 
        custom_id="ticket_manage", 
        emoji="⚙️"
    )
    async def manage_callback(self, interaction: discord.Interaction, button: discord.ui.Button):
        is_staff = any(role.id in SUPPORT_ROLE_IDS for role in interaction.user.roles)
        if not is_staff and not interaction.user.guild_permissions.administrator:
            await interaction.response.send_message("❌ ليس لديك صلاحية لإدارة هذه التذكرة!", ephemeral=True)
            return

        view = ManageTicketView()
        await interaction.response.send_message("اختر إجراء:", view=view, ephemeral=True)


class ManageTicketView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=60)

    @discord.ui.select(
        placeholder="اختر إجراء | Select Action",
        options=[
            discord.SelectOption(label="تغيير الاسم | Rename", value="rename", emoji="✏️"),
            discord.SelectOption(label="إضافة عضو | Add User", value="add_user", emoji="➕"),
            discord.SelectOption(label="إزالة عضو | Remove User", value="remove_user", emoji="➖"),
        ]
    )
    async def select_callback(self, interaction: discord.Interaction, select: discord.ui.Select):
        action = select.values[0]
        
        if action == "rename":
            await interaction.response.send_modal(RenameModal())
        elif action == "add_user":
            await interaction.response.send_message(
                "يرجى عمل منشن للعضو الذي تريد إضافته في الشات.", 
                ephemeral=True
            )
            
            def check(m):
                return m.author == interaction.user and m.channel == interaction.channel and m.mentions
            
            try:
                msg = await bot.wait_for('message', check=check, timeout=30.0)
                user_to_add = msg.mentions[0]
                await interaction.channel.set_permissions(
                    user_to_add, read_messages=True, send_messages=True
                )
                await interaction.channel.send(
                    f"✅ تم إضافة {user_to_add.mention} إلى التذكرة."
                )
                try: await msg.delete() 
                except: pass
            except asyncio.TimeoutError:
                await interaction.followup.send("⏰ انتهى الوقت.", ephemeral=True)
                
        elif action == "remove_user":
            await interaction.response.send_message(
                "يرجى عمل منشن للعضو الذي تريد إزالته في الشات.", 
                ephemeral=True
            )
            
            def check(m):
                return m.author == interaction.user and m.channel == interaction.channel and m.mentions
            
            try:
                msg = await bot.wait_for('message', check=check, timeout=30.0)
                user_to_remove = msg.mentions[0]
                await interaction.channel.set_permissions(user_to_remove, overwrite=None)
                await interaction.channel.send(
                    f"✅ تم إزالة {user_to_remove.mention} من التذكرة."
                )
                try: await msg.delete() 
                except: pass
            except asyncio.TimeoutError:
                await interaction.followup.send("⏰ انتهى الوقت.", ephemeral=True)


class RenameModal(discord.ui.Modal, title="تغيير اسم التذكرة"):
    name = discord.ui.TextInput(label="الاسم الجديد", placeholder="new-name")

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.channel.edit(name=self.name.value)
        await interaction.response.send_message(
            f"✅ تم تغيير اسم التذكرة إلى: {self.name.value}", 
            ephemeral=True
        )


class CloseConfirmView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(
        label="✅ تأكيد الإغلاق | Confirm Close", 
        style=discord.ButtonStyle.danger, 
        custom_id="confirm_close_btn"
    )
    async def confirm_callback(self, interaction: discord.Interaction, button: discord.ui.Button):
        close_key = f"close_{interaction.channel.id}"
        if close_key in processing_actions:
            await interaction.response.defer()
            return
        
        processing_actions.add(close_key)
        try:
            channel = interaction.channel
            guild = interaction.guild
            closed_by = interaction.user

            # Acknowledge the interaction
            await interaction.response.send_message(
                "🔒 جاري إغلاق التذكرة وحفظها في السجلات... ⏳"
            )

            # Generate transcript
            transcript = await generate_transcript(channel)

            # Get or create Logs category
            logs_category = await get_or_create_category(guild, LOGS_CATEGORY_NAME)

            # Get ticket owner info from channel topic
            ticket_owner_id = None
            ticket_type = "unknown"
            if channel.topic:
                parts = channel.topic.split(" | ")
                if len(parts) >= 1 and parts[0].isdigit():
                    ticket_owner_id = int(parts[0])
                if len(parts) >= 2:
                    ticket_type = parts[1]

            ticket_owner = None
            if ticket_owner_id:
                try:
                    ticket_owner = await guild.fetch_member(ticket_owner_id)
                except:
                    ticket_owner = None

            # Create the log embed
            log_embed = discord.Embed(
                title=f"📋 سجل التذكرة | {channel.name}",
                description=(
                    f"تم إغلاق هذه التذكرة وأرشفتها.\n"
                    f"━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
                ),
                color=EMBED_COLOR_LOG,
                timestamp=datetime.now()
            )
            log_embed.add_field(
                name="👤 صاحب التذكرة", 
                value=ticket_owner.mention if ticket_owner else f"ID: {ticket_owner_id}", 
                inline=True
            )
            log_embed.add_field(
                name="🔒 أغلقت بواسطة", 
                value=closed_by.mention, 
                inline=True
            )
            log_embed.add_field(
                name="📌 النوع", 
                value=ticket_type, 
                inline=True
            )
            log_embed.add_field(
                name="📅 تاريخ الإغلاق", 
                value=f"<t:{int(datetime.now().timestamp())}:F>", 
                inline=False
            )
            log_embed.set_footer(text="نظام التذاكر • Ticket Logs")

            # Lock the channel - remove send permission for everyone
            overwrites = {
                guild.default_role: discord.PermissionOverwrite(
                    read_messages=False, send_messages=False
                ),
                guild.me: discord.PermissionOverwrite(
                    read_messages=True, send_messages=True, 
                    manage_channels=True
                )
            }
            
            # Support roles can still view logs
            for role_id in SUPPORT_ROLE_IDS:
                role = guild.get_role(role_id)
                if role:
                    overwrites[role] = discord.PermissionOverwrite(
                        read_messages=True, send_messages=False
                    )

            # Ticket owner is not added to overwrites, so they lose access

            await asyncio.sleep(2)

            # Rename channel to show it's closed
            closed_name = f"closed-{channel.name.replace('ticket-', '')}"

            # Move to logs category & lock it
            await channel.edit(
                name=closed_name,
                category=logs_category,
                overwrites=overwrites,
                topic=f"[CLOSED] {channel.topic or ''}"
            )

            # Send the log embed in the archived channel
            await channel.send(embed=log_embed)

            # Send transcript as a file
            if transcript:
                transcript_file = discord.File(
                    fp=__import__('io').BytesIO(transcript.encode('utf-8')),
                    filename=f"transcript-{channel.name}.txt"
                )
                await channel.send(
                    content="📄 **سجل المحادثة الكامل:**", 
                    file=transcript_file
                )

        except Exception as e:
            print(f"Error closing ticket: {e}")
            try:
                await interaction.followup.send(f"❌ حدث خطأ أثناء الإغلاق: {e}")
            except:
                pass
        finally:
            processing_actions.discard(close_key)

    @discord.ui.button(
        label="❌ إلغاء | Cancel", 
        style=discord.ButtonStyle.secondary, 
        custom_id="cancel_close_btn"
    )
    async def cancel_callback(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_message("✅ تم إلغاء الإغلاق.", ephemeral=True)
        self.stop()


# ==============================================================================
# SLASH COMMANDS
# ==============================================================================
@bot.tree.command(name="setup_tickets", description="إنشاء بانل التذاكر (للآدمن فقط)")
@app_commands.checks.has_permissions(administrator=True)
async def setup_tickets(interaction: discord.Interaction):
    # Defer to avoid timeout
    await interaction.response.defer(ephemeral=True)
    
    print(f"Command setup_tickets invoked by {interaction.user}")
    target_channel = bot.get_channel(TICKET_PANEL_CHANNEL_ID) or interaction.channel
    
    embed = discord.Embed(
        title="🎟️ Support Ticket System",
        description=(
            "Welcome to our support ticket system!\n\n"
            "Select an option from the menu below to open a ticket.\n\n"
            "Our support team will assist you as soon as possible."
        ),
        color=EMBED_COLOR_STORE
    )
    
    # Try to add the banner image
    banner_file = None
    if os.path.exists("banner.png"):
        banner_file = discord.File("banner.png", filename="banner.png")
        embed.set_image(url="attachment://banner.png")
    
    embed.set_footer(text="Kali Store")

    try:
        if banner_file:
            await target_channel.send(file=banner_file, embed=embed, view=TicketLauncherView())
        else:
            await target_channel.send(embed=embed, view=TicketLauncherView())
            
        await interaction.followup.send(
            f"✅ Ticket panel sent to {target_channel.mention} successfully!", 
            ephemeral=True
        )
    except Exception as e:
        print(f"Error sending panel: {e}")
        try:
            await interaction.followup.send(f"❌ حدث خطأ: {e}", ephemeral=True)
        except:
            pass


@bot.command(name="settickets")
@commands.has_permissions(administrator=True)
async def setup_prefix(ctx):
    """Prefix command fallback for setting up tickets."""
    print(f"Prefix command !settickets invoked by {ctx.author}")
    target_channel = bot.get_channel(TICKET_PANEL_CHANNEL_ID) or ctx.channel
    
    embed = discord.Embed(
        title="📩 نظام التذاكر | Ticket System",
        description=(
            "━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
            "للحصول على المساعدة أو لشراء منتج، اختر القسم المناسب من القائمة أدناه.\n\n"
            "**✉️ الدعم الفني** — مساعدة واستفسارات تقنية\n"
            "**🛒 شراء سكربت** — شراء سكربتات وملفات FiveM\n"
            "**⚡ طلب سكربت خاص** — طلب تطوير سكربت مخصص\n"
            "**🔧 مشكلة بالمنتج** — دعم لمنتج تم شراؤه\n\n"
            "سيقوم فريق الدعم بالرد عليك في أسرع وقت ممكن ⚡\n\n"
            "━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
        ),
        color=EMBED_COLOR_STORE
    )
    embed.set_footer(text="FiveM Store • Ticket System")

    try:
        await target_channel.send(embed=embed, view=TicketLauncherView())
        await ctx.send(f"✅ تم إرسال بانل التذاكر إلى {target_channel.mention}")
    except Exception as e:
        await ctx.send(f"❌ حدث خطأ: {e}")


@bot.tree.command(name="close", description="إغلاق التذكرة الحالية")
async def close_ticket(interaction: discord.Interaction):
    """Quick close command for the current ticket channel."""
    if not interaction.channel.name.startswith("ticket-"):
        await interaction.response.send_message(
            "❌ هذا الأمر يعمل فقط داخل قناة تذكرة!", 
            ephemeral=True
        )
        return
    
    await interaction.response.send_message(
        "⚠️ هل أنت متأكد من إغلاق التذكرة؟\nسيتم حفظ المحادثة في سجل التذاكر.",
        view=CloseConfirmView(),
        ephemeral=True
    )


@bot.tree.command(name="add", description="إضافة عضو للتذكرة")
@app_commands.describe(user="العضو المراد إضافته")
async def add_user(interaction: discord.Interaction, user: discord.Member):
    if not interaction.channel.name.startswith("ticket-"):
        await interaction.response.send_message(
            "❌ هذا الأمر يعمل فقط داخل قناة تذكرة!", 
            ephemeral=True
        )
        return
        
    is_staff = any(role.id in SUPPORT_ROLE_IDS for role in interaction.user.roles)
    if not is_staff and not interaction.user.guild_permissions.administrator:
        await interaction.response.send_message("❌ ليس لديك صلاحية لإضافة أعضاء!", ephemeral=True)
        return
    
    await interaction.channel.set_permissions(
        user, read_messages=True, send_messages=True
    )
    await interaction.response.send_message(
        f"✅ تم إضافة {user.mention} إلى التذكرة."
    )


@bot.tree.command(name="remove", description="إزالة عضو من التذكرة")
@app_commands.describe(user="العضو المراد إزالته")
async def remove_user(interaction: discord.Interaction, user: discord.Member):
    if not interaction.channel.name.startswith("ticket-"):
        await interaction.response.send_message(
            "❌ هذا الأمر يعمل فقط داخل قناة تذكرة!", 
            ephemeral=True
        )
        return

    is_staff = any(role.id in SUPPORT_ROLE_IDS for role in interaction.user.roles)
    if not is_staff and not interaction.user.guild_permissions.administrator:
        await interaction.response.send_message("❌ ليس لديك صلاحية لإزالة أعضاء!", ephemeral=True)
        return
    
    await interaction.channel.set_permissions(user, overwrite=None)
    await interaction.response.send_message(
        f"✅ تم إزالة {user.mention} من التذكرة."
    )


class AdView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)
        self.add_item(discord.ui.Button(
            label="دخول السيرفر | Join Server", 
            style=discord.ButtonStyle.link, 
            url="https://discord.gg/efNerHD4", 
            emoji="🔗"
        ))

@bot.tree.command(name="send_ad", description="إرسال إعلان المتجر إلى الروم المخصص")
@app_commands.checks.has_permissions(administrator=True)
async def send_ad(interaction: discord.Interaction):
    # Defer to avoid timeout
    await interaction.response.defer(ephemeral=True)
    
    # الهدف هو هذا الروم تحديداً حسب طلبك
    target_channel = interaction.guild.get_channel(1477784414762176657)
    if not target_channel:
        target_channel = interaction.channel # احتياطيا لو الروم اتمسح
        
    embed = discord.Embed(
        title="**من نكون؟ 💼**",
        description=(
            "نحن متجر **Kali** ، متجر متخصص في عالم الفايف إم والأدوات العامة في برنامج الدسكورد 🎮\n"
            "نوفر لك كل ما تحتاجه لبناء وتطوير سيرفرك (فايف ام, دسكورد) بأعلى جودة وأقل الأسعار 🔥\n\n"
            "**خدماتنا تشمل :**\n"
            "🧩 ملفات فايف إم جاهزة لتشغيل سيرفرك بدون أي مشاكل\n"
            "🛠️ ادوات لتعديل الحقوق ونسخ الدسكوردات وغيره...\n"
            "🎨 تعديل ألوان الملفات وتخصيصها حسب رغبتك\n"
            "🔁 نسخ كاملة للسيرفرات الدسكورد\n"
            "💻 خدمات برمجية\n"
            "🔑 بوتات وبرمجيات بجميع الانواع\n"
            "🎁 صنع سكربتات من الصفر (Custom-script)\n\n"
            "**وش يميزنا عن غيرنا؟ 💎**\n"
            "💰 جودة عالية بأسعار رمزية\n"
            "⏰ دعم فني متواصل 24 ساعة\n"
            "💬 رد سريع جدًا خلال أقل من 10 دقائق\n\n"
            "مع متجر **Kali store** ، الجودة والسعر الممتاز يجتمعان في مكان واحد 💙\n"
            "**# لاتسئل ولاتدور ادخل وجرب**\n\n"
        ),
        color=EMBED_COLOR_STORE
    )
    
    # Try to add the banner image
    banner_file = None
    if os.path.exists("banner.png"):
        banner_file = discord.File("banner.png", filename="banner.png")
        embed.set_image(url="attachment://banner.png")
    
    embed.set_footer(text="Kali Store")

    try:
        content = "||@everyone||"
        if banner_file:
            await target_channel.send(content=content, file=banner_file, embed=embed, view=AdView())
        else:
            await target_channel.send(content=content, embed=embed, view=AdView())
            
        await interaction.followup.send(
            f"✅ تم إرسال الإعلان إلى {target_channel.mention} بنجاح!", 
            ephemeral=True
        )
    except Exception as e:
        print(f"Error sending ad: {e}")
        try:
            await interaction.followup.send(f"❌ حدث خطأ: {e}", ephemeral=True)
        except:
            pass



# ==============================================================================
# RUN
# ==============================================================================
if __name__ == "__main__":
    if TOKEN == "YOUR_TOKEN_HERE":
        print("❌ Error: Please put your bot token in the code.")
    else:
        bot.run(TOKEN)
