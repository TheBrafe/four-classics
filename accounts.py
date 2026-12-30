"""Personal accounts and browser sessions for the knowledge graph."""
from collections import Counter
from getpass import getpass
from hashlib import pbkdf2_hmac, sha256
from hmac import compare_digest
import re
from secrets import token_hex, token_urlsafe
from threading import Lock
from time import monotonic, time

from storage import Graph

COOKIE_NAME = "classic_session"
SESSION_SECONDS = 12 * 60 * 60
OWNER_USERNAME = "admin"
LEGACY_OWNER_USERNAME = "kg-admin"


class AccountError(ValueError):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def username(value):
    if not isinstance(value, str) or not re.fullmatch(r"[a-zA-Z0-9_.-]{3,32}", value.strip()):
        raise AccountError("用户名需为 3–32 位字母、数字、点、下划线或连字符。")
    return value.strip().lower()


def compute_hash(password, salt):
    return pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), 600_000).hex()


def password_fields(password):
    if not isinstance(password, str) or not 10 <= len(password) <= 128:
        raise AccountError("密码需为 10–128 个字符。")
    salt = token_hex(16)
    return {"salt": salt, "digest": compute_hash(password, salt)}


def token_digest(token):
    return sha256(token.encode()).hexdigest()


class Accounts:
    def __init__(self, graph):
        self.graph = graph
        self.attempts = Counter()
        self.window = monotonic()
        self.lock = Lock()
        graph.query("""CREATE CONSTRAINT classic_account_username IF NOT EXISTS
                       FOR (a:ClassicAccount) REQUIRE (a.dataset,a.username) IS UNIQUE""")
        graph.query("""CREATE CONSTRAINT classic_session_digest IF NOT EXISTS
                       FOR (s:ClassicSession) REQUIRE (s.dataset,s.digest) IS UNIQUE""")
        graph.query("""CREATE CONSTRAINT classic_review_credit IF NOT EXISTS
                       FOR (c:ClassicReviewCredit) REQUIRE (c.dataset,c.account_id,c.review_id) IS UNIQUE""")
        graph.query("""MATCH (a:ClassicAccount {dataset:$dataset})
                       WHERE a.account_id IS NULL SET a.account_id=randomUUID()""")

    def limit_attempts(self, address):
        with self.lock:
            now = monotonic()
            if now - self.window >= 60:
                self.attempts.clear()
                self.window = now
            if self.attempts[address] >= 15 or self.attempts.total() >= 120:
                raise AccountError("操作过于频繁，请稍后再试。", 429)
            self.attempts[address] += 1

    def create(self, name, password, role="member"):
        name = username(name)
        if name in {OWNER_USERNAME, LEGACY_OWNER_USERNAME} and role != "admin":
            raise AccountError("该用户名由网站保留。")
        rows = self.graph.query("""
            MERGE (a:ClassicAccount {dataset:$dataset,username:$name})
            ON CREATE SET a.salt=$salt,a.password_hash=$digest,a.role=$role,
                          a.created_at=timestamp(),a.account_id=randomUUID()
            RETURN a.salt=$salt AS created
        """, name=name, role=role, **password_fields(password))
        if not rows[0]["created"]:
            raise AccountError("该用户名已存在。", 409)
        return {"username": name, "role": role}

    def login(self, name, password):
        if not isinstance(password, str) or not 1 <= len(password) <= 128:
            raise AccountError("用户名或密码不正确。", 401)
        name = username(name)
        rows = self.graph.query("""
            MATCH (a:ClassicAccount {dataset:$dataset,username:$name})
            RETURN a.salt AS salt,a.password_hash AS digest
        """, name=name)
        account = rows[0] if rows else {"salt": "0"*32, "digest": "0"*64}
        if not compare_digest(compute_hash(password, account["salt"]), account["digest"]) or not rows:
            raise AccountError("用户名或密码不正确。", 401)
        token = token_urlsafe(32)
        now = int(time())
        sessions = self.graph.query("""
            MATCH (a:ClassicAccount {dataset:$dataset,username:$name})
            SET a.salt=a.salt
            WITH a WHERE a.salt=$salt
            OPTIONAL MATCH (a)-[:HAS_SESSION]->(s:ClassicSession {dataset:$dataset})
            WHERE s.expires_at <= $now
            DETACH DELETE s
            WITH DISTINCT a
            CREATE (a)-[:HAS_SESSION]->(:ClassicSession {
                dataset:$dataset,digest:$digest,expires_at:$expires
            })
            RETURN true AS created
        """, name=name, salt=account["salt"], digest=token_digest(token), now=now, expires=now+SESSION_SECONDS)
        if not sessions:
            raise AccountError("用户名或密码不正确。", 401)
        return token

    def current(self, token):
        if not token or not re.fullmatch(r"[A-Za-z0-9_-]{43}", token):
            return None
        rows = self.graph.query("""
            MATCH (a:ClassicAccount {dataset:$dataset})-[:HAS_SESSION]->
                  (s:ClassicSession {dataset:$dataset,digest:$digest})
            WHERE s.expires_at > $now
            RETURN a.username AS username,a.role AS role,a.account_id AS account_id
        """, digest=token_digest(token), now=int(time()))
        return rows[0] if rows else None

    def logout(self, token):
        if token and re.fullmatch(r"[A-Za-z0-9_-]{43}", token):
            self.graph.query("""
                MATCH (s:ClassicSession {dataset:$dataset,digest:$digest}) DETACH DELETE s
            """, digest=token_digest(token))

    def list_users(self, search):
        return self.graph.query("""
            MATCH (a:ClassicAccount {dataset:$dataset})
            WHERE a.username CONTAINS $search
            WITH a ORDER BY a.created_at DESC,a.username LIMIT 100
            OPTIONAL MATCH (c:ClassicReviewCredit {dataset:$dataset,account_id:a.account_id})
            WITH a, count(c) AS reviewed,count(CASE WHEN c.status='approved' THEN 1 END) AS approved,
                   count(CASE WHEN c.status='rejected' THEN 1 END) AS rejected
            RETURN a.username AS username,a.role AS role,reviewed,approved,rejected
            ORDER BY a.created_at DESC,a.username
        """, search=search.lower()[:32])

    def delete_user(self, name):
        name = username(name)
        rows = self.graph.query("""
            MATCH (a:ClassicAccount {dataset:$dataset,username:$name})
            WHERE a.role IN ['member','reviewer']
            OPTIONAL MATCH (a)-[:HAS_SESSION]->(s:ClassicSession {dataset:$dataset})
            DETACH DELETE s
            WITH DISTINCT a
            DETACH DELETE a
            RETURN true AS deleted
        """, name=name)
        if not rows:
            raise AccountError("找不到可删除的普通账号或审查员账号。", 404)

    def reset_admin(self, name, password):
        name = username(name)
        rows = self.graph.query("""
            MERGE (a:ClassicAccount {dataset:$dataset,username:$name})
            ON CREATE SET a.role='admin',a.created_at=timestamp(),a.account_id=randomUUID()
            WITH a WHERE a.role='admin'
            SET a.salt=$salt,a.password_hash=$digest
            WITH a
            OPTIONAL MATCH (a)-[:HAS_SESSION]->(s:ClassicSession {dataset:$dataset})
            DETACH DELETE s
            RETURN DISTINCT a.username AS username
        """, name=name, **password_fields(password))
        if not rows:
            raise AccountError("该用户名已属于普通账号，请用另一管理员用户名恢复访问。", 409)

    def migrate_owner(self):
        self.graph.query("""
            MATCH (a:ClassicAccount {dataset:$dataset,username:$old,role:'admin'})
            WHERE NOT EXISTS {
                MATCH (:ClassicAccount {dataset:$dataset,username:$new})
            }
            SET a.username=$new
        """, old=LEGACY_OWNER_USERNAME, new=OWNER_USERNAME)

    def set_reviewer(self, name, enabled):
        name = username(name)
        if not isinstance(enabled, bool):
            raise AccountError("请选择开通或撤回审查权限。")
        rows = self.graph.query("""
            MATCH (a:ClassicAccount {dataset:$dataset,username:$name})
            WHERE a.role IN ['member','reviewer']
            SET a.role=$role
            RETURN a.username AS username,a.role AS role
        """, name=name, role="reviewer" if enabled else "member")
        if not rows:
            raise AccountError("找不到可调整审查权限的账号。", 404)
        return rows[0]


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="创建知识图谱管理员账号")
    parser.add_argument("username", metavar="用户名")
    parser.add_argument("--first", action="store_true", help="已有管理员时跳过创建")
    parser.add_argument("--reset-admin", action="store_true", help="重置管理员密码并注销旧会话")
    args = parser.parse_args()
    accounts = Accounts(Graph())
    name = username(args.username)
    if name == OWNER_USERNAME:
        accounts.migrate_owner()
    existing = accounts.graph.query("""
        MATCH (a:ClassicAccount {dataset:$dataset,username:$name}) RETURN a.role AS role
    """, name=name)
    if existing and existing[0]["role"] != "admin":
        raise SystemExit(f"用户名 {name} 已被普通账号或审查员占用，请先处理同名账号，再部署管理员。")
    if args.first and existing:
        print(f"管理员 {name} 已存在。")
        raise SystemExit(0)
    password = getpass("输入管理员密码（至少 10 个字符） ")
    if password != getpass("再次输入密码 "):
        raise SystemExit("两次输入的密码不同。")
    try:
        if args.reset_admin:
            accounts.reset_admin(name, password)
            print(f"管理员 {name} 的密码已设置。")
        else:
            account = accounts.create(name, password, "admin")
            print(f"管理员 {account['username']} 已创建。")
    except AccountError as error:
        raise SystemExit(str(error)) from error
