import asyncio
import logging
import discord
import gspread
from discord import app_commands
from discord.ext import tasks
from datetime import datetime, time
import os
from pathlib import Path
from typing import Optional
from dotenv import load_dotenv
from thunder_slip import SDKError

from sheets import (
    THAILAND_TIMEZONE,
    create_payment_sheet,
    get_member_data,
    get_registered_student_id,
    get_unpaid_past_payment_months,
    mark_oldest_unpaid_payment_months,
    register_member,
    update_payment_sheet,
)
from slip import verify_slips

load_dotenv()
TOKEN = os.getenv("BOT_TOKEN")

GUILD_ID = os.getenv("GUILD_ID")
MONTHLY_PAYMENT_AMOUNT = 50.0
MAX_SLIP_SIZE = 4 * 1024 * 1024
logger = logging.getLogger(__name__)


@tasks.loop(time=time(hour=0, tzinfo=THAILAND_TIMEZONE))
async def payment_sheet_creation_schedule():
    today = datetime.now(THAILAND_TIMEZONE).date()
    if today.month == 6 and today.day == 15:
        await asyncio.to_thread(create_payment_sheet, today.year)


class MyBot(discord.Client):

    def __init__(self):
        intents = discord.Intents.default()
        super().__init__(intents=intents)

        self.tree = app_commands.CommandTree(self)

    async def setup_hook(self):
        if not GUILD_ID:
            raise ValueError("GUILD_ID is not set")

        guild = discord.Object(id=int(GUILD_ID))
        self.tree.copy_global_to(guild=guild)
        await self.tree.sync(guild=guild)
        self.tree.clear_commands(guild=None)
        await self.tree.sync()
        print("Guild commands synchronized; global duplicates cleared!")
        
        

bot = MyBot()


def _mask_student_id(student_id):
    student_id = str(student_id).strip()
    if len(student_id) <= 4:
        return "*" * max(len(student_id), 4)
    return "*" * (len(student_id) - 4) + student_id[-4:]


async def _send_command_audit(interaction, action, target=None):
    channel = interaction.channel
    if channel is None:
        raise RuntimeError("Cannot post a public command audit without a channel")

    message = f"{interaction.user.mention} {action}"
    if target is not None:
        message += f" for {target.mention}"
    await channel.send(
        message,
        allowed_mentions=discord.AllowedMentions.none(),
    )


async def _edit_with_payment_qr(interaction, content):
    qr_file = discord.File(
        Path(__file__).with_name("LabQR.jpg"),
        filename="payment-qr.jpg",
    )
    embed = discord.Embed(title="Payment QR code")
    embed.set_image(url="attachment://payment-qr.jpg")
    await interaction.edit_original_response(
        content=content,
        attachments=[qr_file],
        embed=embed,
    )


class RegistrationConfirmation(discord.ui.View):
    def __init__(self, owner_id, discord_id, discord_name, student_id):
        super().__init__(timeout=120)
        self.owner_id = owner_id
        self.discord_id = discord_id
        self.discord_name = discord_name
        self.student_id = student_id
        self.message = None

    async def interaction_check(self, interaction):
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message(
                "Only the user who started this registration can confirm it.",
                ephemeral=True,
            )
            return False
        return True

    async def on_timeout(self):
        if self.message is not None:
            await self.message.edit(
                content="Registration confirmation expired.",
                view=None,
            )

    @discord.ui.button(label="Overwrite", style=discord.ButtonStyle.danger)
    async def overwrite(self, interaction, button):
        await interaction.response.defer()
        await _send_command_audit(
            interaction,
            "confirmed a registration update via `/register`.",
        )
        await asyncio.to_thread(
            register_member,
            self.discord_id,
            self.discord_name,
            self.student_id,
            overwrite=True,
        )
        await interaction.edit_original_response(
            content="Your registration has been updated.",
            view=None,
        )
        self.stop()

    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.secondary)
    async def cancel(self, interaction, button):
        await interaction.response.edit_message(
            content="Registration cancelled.",
            view=None,
        )
        await _send_command_audit(
            interaction,
            "cancelled registration via `/register`.",
        )
        self.stop()


class PaymentSlipModal(discord.ui.Modal, title="Submit payment slips"):
    def __init__(self):
        super().__init__()
        self.slip_upload = discord.ui.FileUpload(min_values=1, max_values=10)
        self.add_item(
            discord.ui.Label(
                text="Bank slip images",
                description=(
                    f"Each accepted slip must be for "
                    f"{MONTHLY_PAYMENT_AMOUNT:g} THB."
                ),
                component=self.slip_upload,
            )
        )

    async def on_submit(self, interaction):
        await interaction.response.defer(ephemeral=True, thinking=True)

        try:
            payment_status = await asyncio.to_thread(
                get_unpaid_past_payment_months,
                str(interaction.user.id),
            )
        except (gspread.exceptions.GSpreadException, ValueError):
            logger.exception("Could not read payment sheet for /pay")
            await interaction.edit_original_response(
                content="I couldn't read the payment sheet. No payments were updated."
            )
            return

        if payment_status["status"] == "not_registered":
            await interaction.edit_original_response(
                content="You need to use `/register` before submitting payment slips."
            )
            return
        if payment_status["status"] == "not_on_sheet":
            await interaction.edit_original_response(
                content=(
                    f"You are not listed on the {payment_status['title']} payment sheet. "
                    "An administrator can run `/update-sheet`."
                )
            )
            return

        due_months = payment_status["unpaid_months"]
        if not due_months:
            await interaction.edit_original_response(
                content="You have no unchecked current or past-month payments."
            )
            return

        attachments = self.slip_upload.values
        image_data = []
        oversized_count = 0
        try:
            for attachment in attachments:
                if attachment.size > MAX_SLIP_SIZE:
                    oversized_count += 1
                    continue
                image_data.append(await attachment.read())
        except discord.HTTPException:
            logger.exception("Could not download uploaded slip images")
            await interaction.edit_original_response(
                content="I couldn't download the uploaded images. No payments were updated."
            )
            return

        if not image_data:
            await interaction.edit_original_response(
                content="No slips could be checked. Each image must be 4 MB or smaller."
            )
            return

        try:
            verification_results = await asyncio.to_thread(
                verify_slips,
                image_data,
                MONTHLY_PAYMENT_AMOUNT,
                len(due_months),
            )
        except (SDKError, RuntimeError):
            logger.exception("Thunder slip verification failed")
            await interaction.edit_original_response(
                content=(
                    "Thunder couldn't verify the slips. No payments were updated; "
                    "please try again later."
                )
            )
            return

        verified_count = sum(result is True for result in verification_results)
        rejected_count = sum(result is False for result in verification_results)
        unavailable_count = sum(result is None for result in verification_results)
        if verified_count == 0:
            message = "No slips were verified; no payment months were updated."
            if unavailable_count:
                message = (
                    "Thunder couldn't verify the slips. No payment months were updated; "
                    "please try again later."
                )
            if rejected_count:
                message += f" {rejected_count} slip(s) were not accepted."
            if oversized_count:
                message += f" {oversized_count} image(s) exceeded the 4 MB limit."
            await interaction.edit_original_response(content=message)
            return

        try:
            update_result = await asyncio.to_thread(
                mark_oldest_unpaid_payment_months,
                str(interaction.user.id),
                verified_count,
            )
        except (gspread.exceptions.GSpreadException, ValueError):
            logger.exception("Could not update payment sheet for /pay")
            await interaction.edit_original_response(
                content=(
                    "The slips were verified, but I couldn't update the payment sheet. "
                    "Please check with an administrator before retrying."
                )
            )
            return

        if update_result["status"] == "not_registered":
            message = "You are no longer registered; no payment months were updated."
        elif update_result["status"] == "not_on_sheet":
            message = (
                f"You are not listed on the {update_result['title']} payment sheet. "
                "No payment months were updated."
            )
        elif update_result["months"]:
            months = ", ".join(update_result["months"])
            message = f"Verified and recorded payment for: {months}."
        else:
            message = "No unchecked payment months were available to update."

        if rejected_count:
            message += f" {rejected_count} slip(s) were not accepted."
        if unavailable_count:
            message += (
                f" Thunder could not verify {unavailable_count} image(s); "
                "please retry those."
            )
        unprocessed_count = len(image_data) - len(verification_results)
        if unprocessed_count:
            if unavailable_count:
                message += (
                    f" {unprocessed_count} image(s) were not checked after "
                    "the Thunder error."
                )
            else:
                message += (
                    f" {unprocessed_count} image(s) were not checked because "
                    "all currently due months were covered."
                )
        if oversized_count:
            message += f" {oversized_count} image(s) exceeded the 4 MB limit."
        await interaction.edit_original_response(content=message)


@bot.event
async def on_ready():
    print(f"Logged in as {bot.user}")
    if not payment_sheet_creation_schedule.is_running():
        payment_sheet_creation_schedule.start()

    today = datetime.now(THAILAND_TIMEZONE).date()
    if today.month == 6 and today.day == 15:
        await asyncio.to_thread(create_payment_sheet, today.year)


@bot.tree.command(
    name="data",
    description="Show your data or look up a student ID"
)
@app_commands.describe(
    student_id="Student ID to look up; omit to show your own data"
)
async def data(
    interaction: discord.Interaction,
    student_id: Optional[str] = None,
):
    await interaction.response.defer(ephemeral=True, thinking=True)
    lookup_by_id = student_id is not None
    if lookup_by_id:
        student_id = student_id.strip()
        if not student_id:
            await interaction.edit_original_response(
                content="Student ID cannot be empty."
            )
            return
        await _send_command_audit(
            interaction,
            f"used `/data` to look up student ID `{student_id}`.",
        )
    else:
        await _send_command_audit(
            interaction,
            "used `/data` to view their own record.",
        )
        student_id = await asyncio.to_thread(
            get_registered_student_id,
            interaction.user.id,
        )
        if student_id is None:
            await interaction.edit_original_response(
                content="You are not registered yet. Use `/register` first."
            )
            return

    member = await asyncio.to_thread(get_member_data, student_id)
    if member is None:
        message = (
            "No member data found for that student ID."
            if lookup_by_id
            else "No member data found for your registered student ID."
        )
        await interaction.edit_original_response(
            content=message
        )
        return

    result = "\n".join(
        f"**{header}:** {value}" for header, value in member.items()
    )
    await interaction.edit_original_response(content=result)


@bot.tree.command(
    name="register",
    description="Register your student ID to your Discord account",
)
@app_commands.describe(student_id="Your student ID")
async def register(interaction: discord.Interaction, student_id: str):
    await interaction.response.defer(ephemeral=True, thinking=True)
    await _send_command_audit(interaction, "used `/register`.")

    student_id = student_id.strip()
    if not student_id:
        await interaction.edit_original_response(content="Student ID cannot be empty.")
        return

    discord_id = str(interaction.user.id)
    discord_name = interaction.user.name

    result = await asyncio.to_thread(
        register_member,
        discord_id,
        discord_name,
        student_id,
    )

    if result["status"] == "exists":
        existing_member = result["member"]
        existing_id = str(existing_member.get("Discord ID", ""))
        existing_name = existing_member.get("Discord Name", "Unknown")
        view = RegistrationConfirmation(
            interaction.user.id,
            discord_id,
            discord_name,
            student_id,
        )
        view.message = await interaction.edit_original_response(
            content=(
                f"Student ID `{student_id}` is already linked to "
                f"**{existing_name}** (<@{existing_id}>, Discord ID `{existing_id}`). "
                "Do you want to overwrite that registration?"
            ),
            view=view,
        )
        return

    await interaction.edit_original_response(content="Registration saved.")


@bot.tree.command(
    name="update-sheet",
    description="Add new eligible students to the current payment sheet",
)
async def update_sheet(interaction: discord.Interaction):
    await interaction.response.defer(ephemeral=True, thinking=True)
    await _send_command_audit(interaction, "used `/update-sheet`.")

    if not interaction.user.guild_permissions.manage_guild:
        await interaction.edit_original_response(
            content="You need Manage Server permission to update the payment sheet.",
        )
        return

    result = await asyncio.to_thread(update_payment_sheet)
    if result["added_count"] == 0:
        message = f"The {result['title']} payment sheet is already up to date."
    else:
        message = (
            f"Added {result['added_count']} new students to the "
            f"{result['title']} payment sheet. Current and past months "
            "are checked."
        )
    await interaction.edit_original_response(content=message)


@bot.tree.command(
    name="pay",
    description="Verify payment slip images and update unpaid months",
)
async def pay(interaction: discord.Interaction):
    await interaction.response.send_modal(PaymentSlipModal())
    await _send_command_audit(interaction, "used `/pay`.")


@bot.tree.command(
    name="check-payment",
    description="Check a member's unpaid current and past-month payments",
)
@app_commands.describe(member="Member to check; leave blank to check yourself")
async def check_payment(
    interaction: discord.Interaction,
    member: Optional[discord.Member] = None,
):
    caller = interaction.user
    target = member or caller
    is_head = isinstance(caller, discord.Member) and any(
        role.name.casefold() == "head" for role in caller.roles
    )
    can_check_target = member is None or member.id == caller.id or is_head
    await interaction.response.defer(ephemeral=True, thinking=True)
    await _send_command_audit(
        interaction,
        "used `/check-payment`.",
        target if can_check_target else None,
    )
    if not can_check_target:
        await _edit_with_payment_qr(
            interaction,
            content="Only members with the `head` role can check someone else's payments."
        )
        return

    result = await asyncio.to_thread(
        get_unpaid_past_payment_months,
        str(target.id),
    )
    if result["status"] == "not_registered":
        message = f"{target.mention} needs to use `/register` first."
    elif result["status"] == "not_on_sheet":
        message = (
            f"{target.mention} is not listed on the {result['title']} payment sheet. "
            "An administrator can run `/update-sheet`."
        )
    elif result["unpaid_months"]:
        months = ", ".join(result["unpaid_months"])
        message = (
            f"{target.mention} has unchecked current or past-month payments on "
            f"{result['title']}: {months}."
        )
    else:
        message = (
            f"{target.mention} has no unchecked current or past-month payments "
            f"on {result['title']}."
        )
    await _edit_with_payment_qr(interaction, message)


bot.run(TOKEN)