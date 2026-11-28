import json
import re
import uuid
import keyring

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path


APP_DIR = Path(__file__).resolve().parent
PROFILES_DIR = APP_DIR / "data" / "profiles"
KEYRING_SERVICE = "DND_Questbook"
CONFIG_VERSION = 1
PROFILE_ID_PATTERN = re.compile(r"^[0-9a-f]{32}$")


class ConfigError(Exception):
    pass


class ProfileNotFoundError(ConfigError):
    pass


class SecretStorageError(ConfigError):
    pass


@dataclass
class ProfileConfig:
    profile_id: str
    profile_name: str
    chat_id: int
    database: str
    created_at: str

    @classmethod
    def from_dict(cls, data: dict):
        if data.get("version") != CONFIG_VERSION:
            raise ConfigError(
                f"Неподдерживаемая версия конфигурации: {data.get('version')}"
            )
        return cls(
            profile_id=str(data["profile_id"]),
            profile_name=str(data["profile_name"]),
            chat_id=int(data["chat_id"]),
            database=str(data["database"]),
            created_at=str(data["created_at"]),
        )

    def to_dict(self):
        return {
            "version": CONFIG_VERSION,
            "profile_id": self.profile_id,
            "profile_name": self.profile_name,
            "chat_id": self.chat_id,
            "database": self.database,
            "created_at": self.created_at,
        }


class ConfigManager:
    def __init__(self, profiles_dir: Path = PROFILES_DIR,
                 service_name: str = KEYRING_SERVICE):
        self.profiles_dir = Path(profiles_dir).resolve()
        self.service_name = service_name
        self.profiles_dir.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def _validate_profile_id(profile_id: str):
        if not isinstance(profile_id, str) or not PROFILE_ID_PATTERN.fullmatch(profile_id):
            raise ConfigError("Некорректный идентификатор профиля.")

    def _get_profile_dir(self, profile_id: str) -> Path:
        self._validate_profile_id(profile_id)
        path = (self.profiles_dir / profile_id).resolve()
        if path.parent != self.profiles_dir:
            raise ConfigError("Недопустимый путь профиля.")
        return path

    def _get_config_path(self, profile_id: str) -> Path:
        return self._get_profile_dir(profile_id) / "config.json"

    @staticmethod
    def _validate_database_name(database: str):
        if not database or not database.strip():
            raise ConfigError("Не указано имя базы данных.")
        if Path(database).name != database or database in {".", ".."}:
            raise ConfigError("Укажите только имя файла базы данных, без пути.")
        if not database.lower().endswith((".db", ".sqlite", ".sqlite3")):
            raise ConfigError("Файл базы данных должен иметь расширение .db, .sqlite или .sqlite3.")

    @staticmethod
    def _validate_profile_name(profile_name: str):
        if not profile_name or not profile_name.strip():
            raise ConfigError("Название кампании не может быть пустым.")
        if len(profile_name.strip()) > 80:
            raise ConfigError("Название кампании слишком длинное (максимум 80 символов).")

    def _save_config(self, profile: ProfileConfig):
        profile_dir = self._get_profile_dir(profile.profile_id)
        profile_dir.mkdir(parents=True, exist_ok=True)
        config_path = self._get_config_path(profile.profile_id)
        temp_path = config_path.with_suffix(".tmp")
        try:
            with temp_path.open("w", encoding="utf-8") as file:
                json.dump(profile.to_dict(), file, ensure_ascii=False, indent=4)
            temp_path.replace(config_path)
        except OSError as error:
            try:
                temp_path.unlink(missing_ok=True)
            except OSError:
                pass
            raise ConfigError(f"Не удалось сохранить конфигурацию: {error}") from error

    def create_profile(self, profile_name: str, bot_token: str,
                       chat_id: int, database: str = "quests.db") -> ProfileConfig:
        self._validate_profile_name(profile_name)
        token = (bot_token or "").strip()
        if not token:
            raise ConfigError("Токен Telegram-бота не указан.")
        try:
            chat_id = int(chat_id)
        except (TypeError, ValueError) as error:
            raise ConfigError("ID Telegram-чата должен быть числом.") from error
        self._validate_database_name(database)

        profile_id = uuid.uuid4().hex
        profile = ProfileConfig(
            profile_id=profile_id,
            profile_name=profile_name.strip(),
            chat_id=chat_id,
            database=database.strip(),
            created_at=datetime.now().astimezone().isoformat(timespec="seconds"),
        )

        try:
            keyring.set_password(self.service_name, profile_id, token)
        except Exception as error:
            raise SecretStorageError(
                "Не удалось сохранить токен в системном хранилище Windows."
            ) from error

        try:
            self._save_config(profile)
        except Exception:
            try:
                keyring.delete_password(self.service_name, profile_id)
            except Exception:
                pass
            raise
        return profile

    def get_profile(self, profile_id: str) -> ProfileConfig:
        path = self._get_config_path(profile_id)
        if not path.is_file():
            raise ProfileNotFoundError(f"Профиль {profile_id} не найден.")
        try:
            with path.open("r", encoding="utf-8") as file:
                data = json.load(file)
            profile = ProfileConfig.from_dict(data)
            if profile.profile_id != profile_id:
                raise ConfigError("ID профиля в файле не совпадает с именем папки.")
            self._validate_profile_name(profile.profile_name)
            self._validate_database_name(profile.database)
            return profile
        except ConfigError:
            raise
        except (OSError, json.JSONDecodeError, KeyError, TypeError, ValueError) as error:
            raise ConfigError(f"Не удалось прочитать профиль {profile_id}: {error}") from error

    def list_profiles(self) -> list[ProfileConfig]:
        profiles = []
        for folder in self.profiles_dir.iterdir():
            if folder.is_dir() and (folder / "config.json").is_file():
                profiles.append(self.get_profile(folder.name))
        return sorted(profiles, key=lambda item: item.profile_name.casefold())

    def get_bot_token(self, profile_id: str) -> str:
        self.get_profile(profile_id)
        try:
            token = keyring.get_password(self.service_name, profile_id)
        except Exception as error:
            raise SecretStorageError("Не удалось получить токен из системного хранилища.") from error
        if not token:
            raise SecretStorageError("Токен не найден в системном хранилище. Обновите токен профиля.")
        return token

    def update_bot_token(self, profile_id: str, new_token: str):
        self.get_profile(profile_id)
        token = (new_token or "").strip()
        if not token:
            raise ConfigError("Новый токен не может быть пустым.")
        try:
            keyring.set_password(self.service_name, profile_id, token)
        except Exception as error:
            raise SecretStorageError("Не удалось обновить токен.") from error

    def update_profile(self, profile_id: str, profile_name=None,
                       chat_id=None, database=None) -> ProfileConfig:
        profile = self.get_profile(profile_id)
        if profile_name is not None:
            self._validate_profile_name(profile_name)
            profile.profile_name = profile_name.strip()
        if chat_id is not None:
            try:
                profile.chat_id = int(chat_id)
            except (TypeError, ValueError) as error:
                raise ConfigError("ID чата должен быть числом.") from error
        if database is not None:
            self._validate_database_name(database)
            profile.database = database.strip()
        self._save_config(profile)
        return profile

    def delete_profile(self, profile_id: str):
        self.get_profile(profile_id)
        try:
            keyring.delete_password(self.service_name, profile_id)
        except keyring.errors.PasswordDeleteError:
            pass
        except Exception as error:
            raise SecretStorageError("Не удалось удалить токен из системного хранилища.") from error

        config_path = self._get_config_path(profile_id)
        config_path.unlink(missing_ok=True)
        profile_dir = self._get_profile_dir(profile_id)
        try:
            profile_dir.rmdir()  # Только если папка пустая; БД не удаляем.
        except OSError:
            pass
