"""Sets a new password from the command line, for an admin who cannot sign in.

``python -m evenbeam.auth.reset <username>`` reads the password from the
standard input, so it is not in the shell history or the process list.
"""

import asyncio
import sys

from pydantic import ValidationError

from evenbeam.config.settings import StudioConfig
from evenbeam.db import Database
from evenbeam.errors import StudioError

from .accounts import AccountService
from .credentials import Passwords
from .models import PasswordReset
from .throttle import LoginThrottle


class PasswordResetCommand:
    @classmethod
    def entry(cls, arguments: list[str]) -> int:
        if len(arguments) != 1:
            print("usage: python -m evenbeam.auth.reset <username>", file=sys.stderr)
            return 2
        try:
            body = PasswordReset(password=sys.stdin.readline().rstrip("\r\n"))
            asyncio.run(cls.run(arguments[0], body.password))
        except ValidationError:
            print("the password needs 12 to 1024 characters", file=sys.stderr)
            return 1
        except StudioError as error:
            print(error, file=sys.stderr)
            return 1
        print(f"New password set for '{arguments[0]}'.")
        return 0

    @staticmethod
    async def run(username: str, password: str) -> None:
        database = Database(StudioConfig.from_env().database_url)
        try:
            accounts = AccountService(database, Passwords(), LoginThrottle())
            await accounts.reset_password(None, username, password)
        finally:
            await database.close()


if __name__ == "__main__":
    sys.exit(PasswordResetCommand.entry(sys.argv[1:]))
