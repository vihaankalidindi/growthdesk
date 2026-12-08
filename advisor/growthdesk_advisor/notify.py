"""Opt-in, generic notifications. No portfolio details leave the Mac."""
from __future__ import annotations

from email.message import EmailMessage
from email.utils import parseaddr
from typing import Protocol
import asyncio
import os
import re
import smtplib
import ssl
import sys

import httpx


TITLE = "GrowthDesk review available"
MESSAGE = "A saved portfolio risk check needs your attention. Open GrowthDesk on your Mac to review the evidence."


class NotificationError(Exception):
    pass


class Notifier(Protocol):
    async def send(self, channel: str) -> str: ...


class ConfiguredNotifier:
    def __init__(self, env: dict[str, str] | None = None):
        self.env = env if env is not None else os.environ

    def _email_ready(self) -> bool:
        return all(self.env.get(name) for name in (
            "GROWTHDESK_SMTP_HOST", "GROWTHDESK_SMTP_USER", "GROWTHDESK_SMTP_PASSWORD",
            "GROWTHDESK_SMTP_TO"))

    async def send(self, channel: str) -> str:
        try:
            if channel == "local":
                await self._local()
            elif channel == "ntfy":
                await self._ntfy()
            elif channel == "email":
                await self._email()
            else:
                raise NotificationError("Choose a supported notification channel")
            return channel
        except NotificationError:
            if channel != "email" and self._email_ready():
                await self._email()
                return "email fallback"
            raise

    async def _local(self) -> None:
        if sys.platform != "darwin":
            raise NotificationError("Local notifications require macOS")
        try:
            process = await asyncio.create_subprocess_exec(
                "osascript", "-e", f'display notification "{MESSAGE}" with title "{TITLE}"',
                stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
            try:
                await asyncio.wait_for(process.wait(), timeout=5)
            except asyncio.TimeoutError:
                process.kill()
                await process.wait()
                raise
            if process.returncode != 0:
                raise NotificationError("macOS did not accept the notification")
        except (OSError, asyncio.TimeoutError) as error:
            raise NotificationError("macOS notification service is unavailable") from error

    async def _ntfy(self) -> None:
        topic = self.env.get("GROWTHDESK_NTFY_TOPIC", "")
        if not re.fullmatch(r"[A-Za-z0-9_-]{8,64}", topic):
            raise NotificationError("Set a private GROWTHDESK_NTFY_TOPIC in .env to use ntfy")
        headers = {"Title": TITLE, "Priority": "default", "Tags": "chart_with_upwards_trend"}
        if self.env.get("GROWTHDESK_NTFY_TOKEN"):
            headers["Authorization"] = "Bearer " + self.env["GROWTHDESK_NTFY_TOKEN"]
        try:
            async with httpx.AsyncClient(timeout=8, trust_env=False) as client:
                response = await client.post("https://ntfy.sh/" + topic, content=MESSAGE.encode(),
                                             headers=headers)
                response.raise_for_status()
        except httpx.HTTPError as error:
            raise NotificationError("ntfy could not deliver the notification") from error

    async def _email(self) -> None:
        if not self._email_ready():
            raise NotificationError("Complete the SMTP settings in .env to use email")
        recipient = self.env["GROWTHDESK_SMTP_TO"]
        sender = self.env.get("GROWTHDESK_SMTP_FROM") or self.env["GROWTHDESK_SMTP_USER"]
        if ("\n" in recipient or "\r" in recipient or "\n" in sender or "\r" in sender
                or parseaddr(recipient)[1] != recipient or parseaddr(sender)[1] != sender):
            raise NotificationError("SMTP email addresses are invalid")
        try:
            port = int(self.env.get("GROWTHDESK_SMTP_PORT", "587"))
            if not 1 <= port <= 65535:
                raise ValueError("Invalid port")
        except ValueError as error:
            raise NotificationError("SMTP port is invalid") from error

        def deliver() -> None:
            message = EmailMessage()
            message["From"] = sender
            message["To"] = recipient
            message["Subject"] = TITLE
            message.set_content(MESSAGE)
            with smtplib.SMTP(self.env["GROWTHDESK_SMTP_HOST"], port, timeout=8) as smtp:
                smtp.starttls(context=ssl.create_default_context())
                smtp.login(self.env["GROWTHDESK_SMTP_USER"], self.env["GROWTHDESK_SMTP_PASSWORD"])
                smtp.send_message(message)

        try:
            await asyncio.to_thread(deliver)
        except (OSError, smtplib.SMTPException) as error:
            raise NotificationError("Email notification could not be delivered") from error
