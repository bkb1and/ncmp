import base64
import os
from typing import Dict, Optional

import nacl.encoding
import nacl.public
import requests

from ..utils.logger import Logger


class GitHubService:
    API_VERSION = "2022-11-28"
    REQUEST_TIMEOUT = 30

    def __init__(self, logger: Logger):
        self.logger = logger
        self.api_base = "https://api.github.com"
        self.last_error = ""
        self.token = (os.environ.get("GH_TOKEN") or "").strip()
        repo = (os.environ.get("GH_REPO") or "").strip().strip("/")

        if not self.token:
            raise ValueError(
                "GitHub Token未设置，无法更新Secrets；"
                "请在 Actions Secrets 中配置 GH_TOKEN"
            )

        repo_parts = repo.split("/")
        if len(repo_parts) != 2 or not all(repo_parts):
            raise ValueError(
                "GitHub仓库信息不完整；GH_REPO 应为 owner/repository"
            )

        self.repo_owner, self.repo_name = repo_parts

        if not self.repo_owner or not self.repo_name:
            raise ValueError("GitHub仓库信息不完整")

        self.headers = {
            "Authorization": f"Bearer {self.token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": self.API_VERSION,
            "User-Agent": "ncmp-cookie-refresh",
        }

    def _api_error(self, response: requests.Response, operation: str) -> str:
        """格式化 GitHub 错误，不包含 Authorization 头或 Secret 值。"""
        try:
            payload = response.json()
        except ValueError:
            payload = {}

        message = payload.get("message") if isinstance(payload, dict) else None
        detail = f"{response.status_code}"
        if response.reason:
            detail += f" {response.reason}"
        if message:
            detail += f": {message}"

        hints = {
            401: "GH_TOKEN 无效、已过期或已被撤销",
            403: "GH_TOKEN 缺少 Actions Secrets 的写权限，或需要通过组织 SSO 授权",
            404: "GH_REPO 不正确，或 GH_TOKEN 无权访问该仓库",
            422: "Secret 名称或请求参数无效",
        }
        hint = hints.get(response.status_code)
        if hint:
            detail += f"；提示: {hint}"

        self.last_error = f"{operation}: {detail}"
        return self.last_error

    def get_public_key(self) -> Optional[Dict]:
        """获取仓库的公钥，用于加密secrets"""
        try:
            url = f"{self.api_base}/repos/{self.repo_owner}/{self.repo_name}/actions/secrets/public-key"
            response = requests.get(
                url, headers=self.headers, timeout=self.REQUEST_TIMEOUT
            )

            if response.status_code != 200:
                self.logger.error(self._api_error(response, "获取 GitHub Secrets 公钥失败"))
                return None

            self.last_error = ""
            return response.json()
        except requests.RequestException as exc:
            self.last_error = f"获取 GitHub Secrets 公钥时网络请求失败: {exc}"
            self.logger.error(self.last_error)
            return None
        except (ValueError, KeyError) as exc:
            self.last_error = f"获取 GitHub Secrets 公钥时响应无效: {exc}"
            self.logger.error(self.last_error)
            return None
        except Exception as exc:
            self.last_error = f"获取 GitHub Secrets 公钥时出错: {exc}"
            self.logger.error(self.last_error)
            return None

    def encrypt_secret(self, public_key: str, public_key_id: str, secret_value: str) -> Dict:
        """使用仓库的公钥加密secret值"""
        try:
            # 解码公钥
            public_key_bytes = base64.b64decode(public_key)
            
            # 创建加密盒
            box = nacl.public.SealedBox(nacl.public.PublicKey(public_key_bytes))
            
            # 加密值
            encrypted = box.encrypt(secret_value.encode("utf-8"))
            encrypted_value = base64.b64encode(encrypted).decode("utf-8")
            
            return {
                "encrypted_value": encrypted_value,
                "key_id": public_key_id
            }
        except Exception as exc:
            self.last_error = f"加密 GitHub Secret 时出错: {exc}"
            self.logger.error(self.last_error)
            raise

    def update_secret(self, secret_name: str, secret_value: str) -> bool:
        """更新GitHub仓库中的secret"""
        try:
            if not secret_value:
                self.last_error = f"更新 GitHub Secret '{secret_name}' 失败: 值为空"
                self.logger.error(self.last_error)
                return False

            # 获取公钥
            key_data = self.get_public_key()
            if not key_data:
                return False

            # 加密secret值
            encrypted_data = self.encrypt_secret(
                key_data["key"],
                key_data["key_id"],
                secret_value
            )
            
            # 更新secret
            url = f"{self.api_base}/repos/{self.repo_owner}/{self.repo_name}/actions/secrets/{secret_name}"
            payload = {
                "encrypted_value": encrypted_data["encrypted_value"],
                "key_id": encrypted_data["key_id"]
            }

            response = requests.put(
                url,
                headers=self.headers,
                json=payload,
                timeout=self.REQUEST_TIMEOUT,
            )

            if response.status_code not in (201, 204):
                self.logger.error(
                    self._api_error(
                        response, f"更新 GitHub Secret '{secret_name}' 失败"
                    )
                )
                return False

            self.last_error = ""
            self.logger.info(f"成功更新 GitHub Secret: {secret_name}")
            return True

        except requests.RequestException as exc:
            self.last_error = f"更新 GitHub Secret '{secret_name}' 时网络请求失败: {exc}"
            self.logger.error(self.last_error)
            return False
        except (KeyError, ValueError) as exc:
            self.last_error = f"更新 GitHub Secret '{secret_name}' 时数据无效: {exc}"
            self.logger.error(self.last_error)
            return False
        except Exception as exc:
            self.last_error = f"更新 GitHub Secret '{secret_name}' 时出错: {exc}"
            self.logger.error(self.last_error)
            return False

    def update_cookies(self, cookies: Dict[str, str]) -> bool:
        """更新Cookie相关的secrets"""
        try:
            results = []
            for key, value in cookies.items():
                result = self.update_secret(key, value)
                results.append(result)

            if all(results):
                self.last_error = ""
                return True

            self.last_error = self.last_error or "至少一个 GitHub Secret 更新失败"
            self.logger.error(f"Cookie Secrets 更新失败: {self.last_error}")
            return False
        except Exception as exc:
            self.last_error = f"更新 Cookie Secrets 时出错: {exc}"
            self.logger.error(self.last_error)
            return False
