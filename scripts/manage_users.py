"""Offline user provisioning. Password is prompted, never accepted in CLI arguments."""

import argparse
import getpass
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.workbench.app import connection
from src.workbench.security import ROLES, provision


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("username")
    parser.add_argument("--role", choices=sorted(ROLES), required=True)
    args = parser.parse_args()
    password = getpass.getpass("Password (12+ characters): ")
    if password != getpass.getpass("Confirm password: "):
        parser.error("Passwords do not match")
    provision(connection, args.username, password, args.role)
    print("User saved; previous sessions revoked.")


if __name__ == "__main__":
    main()
