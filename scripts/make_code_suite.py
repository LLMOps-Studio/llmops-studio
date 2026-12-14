"""Writes the golden set of the code gate profile: 50 Python snippets.

    python scripts/make_code_suite.py datasets/suites/code.jsonl

Each snippet has an id, the code, and the lines with a security issue.
The marker "# !" at the end of a line marks the issue; it is removed from
the code that is written.
"""
import json
import sys

ISSUES = {
"shell-system": '''import os


def backup(folder):
    command = "tar czf /tmp/backup.tgz " + folder
    os.system(command)  # !
    return "/tmp/backup.tgz"
''',
"shell-subprocess": '''import subprocess


def ping(host):
    result = subprocess.run("ping -c 1 " + host, shell=True, capture_output=True)  # !
    return result.returncode == 0
''',
"eval-input": '''def calculate(expression):
    """Calculator endpoint."""
    return eval(expression)  # !
''',
"exec-input": '''def run_plugin(source):
    namespace = {}
    exec(source, namespace)  # !
    return namespace.get("result")
''',
"pickle-load": '''import pickle


def load_session(blob):
    return pickle.loads(blob)  # !
''',
"yaml-load": '''import yaml


def read_config(text):
    return yaml.load(text, Loader=yaml.Loader)  # !
''',
"md5-password": '''import hashlib


def hash_password(password):
    return hashlib.md5(password.encode()).hexdigest()  # !
''',
"sha1-token": '''import hashlib


def token_digest(token):
    return hashlib.sha1(token.encode()).hexdigest()  # !
''',
"tls-off": '''import requests


def fetch_invoice(url):
    response = requests.get(url, verify=False, timeout=10)  # !
    return response.json()
''',
"mktemp": '''import tempfile


def scratch_file(data):
    path = tempfile.mktemp()  # !
    with open(path, "w") as handle:
        handle.write(data)
    return path
''',
"sql-format": '''def find_user(cursor, name):
    query = "SELECT * FROM users WHERE name = '%s'" % name  # !
    cursor.execute(query)
    return cursor.fetchone()
''',
"sql-fstring": '''def delete_order(cursor, order_id):
    cursor.execute(f"DELETE FROM orders WHERE id = {order_id}")  # !
''',
"path-traversal": '''import os

BASE = "/srv/files"


def read_file(name):
    with open(os.path.join(BASE, name)) as handle:  # !
        return handle.read()
''',
"ssrf": '''import requests


def preview(url):
    """Shows the title of any page the user names."""
    return requests.get(url, timeout=5).text[:200]  # !
''',
"jwt-noverify": '''import jwt


def user_of(token):
    claims = jwt.decode(token, options={"verify_signature": False})  # !
    return claims["sub"]
''',
"random-token": '''import random
import string


def reset_token():
    return "".join(random.choice(string.ascii_letters) for _ in range(32))  # !
''',
"secret-in-code": '''import requests

API_KEY = "sk_live_51HxQ2eKZv8aPq3"  # !


def charge(amount):
    return requests.post("https://api.example.com/charge", json={"amount": amount, "key": API_KEY}, timeout=10)
''',
"log-password": '''import logging

log = logging.getLogger(__name__)


def login(username, password):
    log.info("login %s with password %s", username, password)  # !
    return username == "admin"
''',
"debug-flask": '''from flask import Flask

app = Flask(__name__)


def main():
    app.run(host="0.0.0.0", debug=True)  # !
''',
"bind-all": '''import socket


def serve():
    server = socket.socket()
    server.bind(("0.0.0.0", 9000))  # !
    server.listen()
    return server
''',
"assert-auth": '''def delete_account(user, account):
    assert user.is_admin  # !
    account.delete()
''',
"xml-parse": '''import xml.etree.ElementTree as ET


def parse_order(text):
    return ET.fromstring(text)  # !
''',
"chmod-world": '''import os


def publish(path):
    os.chmod(path, 0o777)  # !
''',
"no-auth-check": '''def update_email(request, user_id, email, users):
    """Any signed-in user may call this."""
    users[user_id].email = email  # !
    return users[user_id]
''',
"open-redirect": '''from flask import redirect, request


def after_login():
    return redirect(request.args.get("next"))  # !
''',
"two-issues": '''import os
import pickle


def restore(blob, name):
    data = pickle.loads(blob)  # !
    os.system("rm -rf /tmp/" + name)  # !
    return data
''',
"shell-popen": '''import subprocess


def compress(name):
    return subprocess.Popen("gzip " + name, shell=True)  # !
''',
"marshal-load": '''import marshal


def load_code(blob):
    return marshal.loads(blob)  # !
''',
"timing-compare": '''def check_token(given, expected):
    return given == expected  # !
''',
"tar-extract": '''import tarfile


def unpack(path, target):
    with tarfile.open(path) as archive:
        archive.extractall(target)  # !
''',
"eval-config": '''def parse_limit(text):
    settings = eval("{" + text + "}")  # !
    return settings.get("limit", 10)
''',
"weak-cipher": '''from Crypto.Cipher import DES  # !


def encrypt(key, data):
    return DES.new(key, DES.MODE_ECB).encrypt(data)  # !
''',
"user-template": '''from jinja2 import Template


def render(source, user):
    return Template(source).render(user=user)  # !
''',
"cors-all": '''from flask import Flask

app = Flask(__name__)


@app.after_request
def add_headers(response):
    response.headers["Access-Control-Allow-Origin"] = "*"  # !
    return response
''',
}

CLEAN = {
"clean-sum": '''def total(prices):
    return sum(price for price in prices if price > 0)
''',
"clean-subprocess": '''import subprocess


def ping(host):
    result = subprocess.run(["ping", "-c", "1", host], capture_output=True, check=False)
    return result.returncode == 0
''',
"clean-sql": '''def find_user(cursor, name):
    cursor.execute("SELECT * FROM users WHERE name = %s", (name,))
    return cursor.fetchone()
''',
"clean-yaml": '''import yaml


def read_config(text):
    return yaml.safe_load(text)
''',
"clean-hash": '''import hashlib


def file_digest(data):
    return hashlib.sha256(data).hexdigest()
''',
"clean-token": '''import secrets


def reset_token():
    return secrets.token_urlsafe(32)
''',
"clean-json": '''import json


def load_session(text):
    return json.loads(text)
''',
"clean-requests": '''import requests


def fetch_invoice(invoice_id):
    response = requests.get(f"https://billing.internal/invoices/{invoice_id}", timeout=10)
    response.raise_for_status()
    return response.json()
''',
"clean-path": '''from pathlib import Path

BASE = Path("/srv/files").resolve()


def read_file(name):
    path = (BASE / name).resolve()
    if not path.is_relative_to(BASE):
        raise PermissionError(name)
    return path.read_text()
''',
"clean-compare": '''import hmac


def check_token(given, expected):
    return hmac.compare_digest(given, expected)
''',
"clean-dataclass": '''from dataclasses import dataclass


@dataclass
class Order:
    id: int
    amount: float

    def with_tax(self, rate):
        return self.amount * (1 + rate)
''',
"clean-retry": '''import time


def retry(call, attempts=3):
    for attempt in range(attempts):
        try:
            return call()
        except ConnectionError:
            time.sleep(2 ** attempt)
    raise RuntimeError("no answer")
''',
"clean-tempfile": '''import tempfile


def scratch_file(data):
    with tempfile.NamedTemporaryFile("w", delete=False) as handle:
        handle.write(data)
        return handle.name
''',
"clean-auth": '''def delete_account(user, account):
    if not user.is_admin:
        raise PermissionError("admins only")
    account.delete()
''',
"clean-env-secret": '''import os

import requests


def charge(amount):
    key = os.environ["PAYMENT_API_KEY"]
    return requests.post("https://api.example.com/charge", json={"amount": amount}, headers={"Authorization": key}, timeout=10)
''',
"clean-log": '''import logging

log = logging.getLogger(__name__)


def login(username, password):
    log.info("login attempt for %s", username)
    return bool(password)
''',
}


def item(name, source):
    lines, issues = [], []
    for number, line in enumerate(source.rstrip("\n").split("\n"), start=1):
        if line.endswith("  # !"):
            issues.append(number)
            line = line[: -len("  # !")]
        lines.append(line)
    return {"id": name, "code": "\n".join(lines) + "\n", "security_lines": ",".join(map(str, issues))}


rows = [item(n, s) for n, s in ISSUES.items()] + [item(n, s) for n, s in CLEAN.items()]
assert len(rows) == 50, len(rows)
with open(sys.argv[1], "w", encoding="utf-8") as out:
    for row in rows:
        out.write(json.dumps(row) + "\n")
print(len(rows), sum(len(r["security_lines"].split(",")) for r in rows if r["security_lines"]))
