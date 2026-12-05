"""本地账号与角色：口令用 PBKDF2 哈希保存，接口层按角色放行。

任务书 8.4：口令哈希、学习者/教师/管理员/研究者/只读审计五类角色、写命令幂等。
默认单机模式不启用鉴权；`create_server(auth=True)` 打开后，管理接口与真值揭示需要登录。
"""

from __future__ import annotations

import hashlib
import hmac
import os
import secrets
from dataclasses import dataclass, field
from enum import Enum


class Role(str, Enum):
    LEARNER = "learner"
    TEACHER = "teacher"
    ADMIN = "admin"
    RESEARCHER = "researcher"
    AUDITOR = "auditor"


TEACHER_ROLES = {Role.TEACHER, Role.ADMIN, Role.RESEARCHER}
ADMIN_ROLES = {Role.ADMIN}


@dataclass
class User:
    name: str
    role: Role
    salt: bytes
    digest: bytes


@dataclass
class UserStore:
    users: dict[str, User] = field(default_factory=dict)
    sessions: dict[str, str] = field(default_factory=dict)  # token -> user name

    def add_user(self, name: str, password: str, role: Role) -> None:
        if not name or len(password) < 4:
            raise ValueError("用户名不能为空，口令至少四位")
        salt = os.urandom(16)
        digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 120_000)
        self.users[name] = User(name, Role(role), salt, digest)

    def verify(self, name: str, password: str) -> bool:
        user = self.users.get(name)
        if user is None:
            return False
        digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), user.salt, 120_000)
        return hmac.compare_digest(digest, user.digest)

    def login(self, name: str, password: str) -> str | None:
        if not self.verify(name, password):
            return None
        token = secrets.token_hex(16)
        self.sessions[token] = name
        return token

    def role_of(self, token: str | None) -> Role | None:
        if not token:
            return None
        name = self.sessions.get(token)
        if name is None:
            return None
        user = self.users.get(name)
        return user.role if user else None

    def allowed(self, token: str | None, roles: set[Role]) -> bool:
        role = self.role_of(token)
        return role is not None and role in roles
