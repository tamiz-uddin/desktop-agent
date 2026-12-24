"""Which AI service handles which job. Each job is a section of the settings file."""

import os
import stat
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

PRESETS = {
    "openai": {
        "base_url": "https://api.openai.com/v1",
        "model": "gpt-6-luna",
        "key_env": "OPENAI_API_KEY",
        # OpenAI's Chat Completions only allows tool calls on this model with
        # reasoning turned off.
        "reasoning_effort": "none",
    },
    "gemini": {
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai/",
        "model": "gemini-3.5-flash-lite",
        "key_env": "GEMINI_API_KEY",
    },
}


class ConfigError(Exception):
    pass


@dataclass
class ModelConfig:
    base_url: str
    model: str
    key_env: str
    reasoning_effort: str | None = None

    @property
    def host(self) -> str:
        return urlsplit(self.base_url).hostname or self.base_url


@dataclass
class VoiceConfig:
    model: str = "gemini-4-live"
    key_env: str = "GEMINI_API_KEY"
    language: str | None = None  # a code such as "bn"; unset lets the model decide


@dataclass
class ClaudeConfig:
    """Claude Code on this computer, used instead of [action] when enabled."""

    enabled: bool = False
    model: str = "claude-sonnet-5-6"


@dataclass
class AgyConfig:
    """Antigravity's command-line tool, used instead of the others when enabled."""

    enabled: bool = False
    model: str = "gemini-helium-low"


@dataclass
class McpConfig:
    """A server the agent starts itself (command, args) or connects to (url)."""

    command: str = ""
    args: list[str] = field(default_factory=list)
    url: str = ""
    pass_keys: list[str] = field(default_factory=list)  # names from keys.env


def config_path() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config"
    return Path(base) / "desktop-agent" / "config.toml"


def keys_path() -> Path:
    return config_path().with_name("keys.env")


def load_key(name: str) -> str | None:
    """An API key from the environment, or else from the private keys file."""
    if value := os.environ.get(name):
        return value
    path = keys_path()
    if not path.exists():
        return None
    if os.name == "posix" and stat.S_IMODE(path.stat().st_mode) & 0o077:
        raise ConfigError(f"Other users can read your keys. Run: chmod 600 {path}")
    for line in path.read_text("utf-8").splitlines():
        key, _, value = line.strip().partition("=")
        if key.strip() == name:
            return value.strip().strip("\"'") or None
    return None


def load_screen_control(path: Path | None = None) -> bool:
    return _switch("screen", "enabled", path or config_path())


def load_open_apps(path: Path | None = None) -> bool:
    """Whether to control apps that were open before this program."""
    return _switch("apps", "already_open", path or config_path())


def load_approve_all(path: Path | None = None) -> bool:
    """Whether to act without asking the user first."""
    return _switch("permissions", "approve_all", path or config_path())


def _switch(name: str, option: str, path: Path) -> bool:
    section = _section(name, path)
    if section.keys() - {option} or not isinstance(section.get(option, False), bool):
        raise ConfigError(f"[{name}] in {path} takes only: {option} = true or false")
    return section.get(option, False)


def load_claude(path: Path | None = None) -> ClaudeConfig | None:
    return _program("claude", ClaudeConfig, path or config_path())


def load_agy(path: Path | None = None) -> AgyConfig | None:
    """Comes before [claude] if both are enabled."""
    return _program("agy", AgyConfig, path or config_path())


def _program(name: str, kind, path: Path):
    try:
        config = kind(**_section(name, path))
    except TypeError as e:
        raise ConfigError(f"[{name}] in {path} takes only enabled and model.") from e
    return config if config.enabled else None


def load_mcp_servers(path: Path | None = None) -> dict[str, McpConfig]:
    path = path or config_path()
    servers = {}
    for name, options in _settings(path).get("mcp", {}).items():
        try:
            server = McpConfig(**options)
        except TypeError as e:
            raise ConfigError(f"Check [mcp.{name}] in {path}: it takes command and args, "
                              "or url, and pass_keys.") from e
        if bool(server.command) == bool(server.url):
            raise ConfigError(f"[mcp.{name}] in {path} needs either command or url.")
        if server.url:
            _check_address(server.url, f"[mcp.{name}] url")
        servers[name] = server
    return servers


def save_screen_control(on: bool) -> None:
    _save_switch("screen", "enabled", on)


def save_open_apps(on: bool) -> None:
    _save_switch("apps", "already_open", on)


def save_claude(on: bool) -> None:
    _save_switch("claude", "enabled", on)


def save_agy(on: bool) -> None:
    _save_switch("agy", "enabled", on)


def save_approve_all(on: bool) -> None:
    _save_switch("permissions", "approve_all", on)


def _save_switch(name: str, option: str, on: bool) -> None:
    """Change only this setting, keeping the rest of the file as it is."""
    path = config_path()
    lines = path.read_text("utf-8").splitlines() if path.exists() else []
    setting = f"{option} = {str(on).lower()}"
    headers = [i for i, line in enumerate(lines) if line.strip().startswith("[")]
    start = next((i for i in headers if lines[i].split("#")[0].strip() == f"[{name}]"), None)
    if start is None:
        lines += ["", f"[{name}]", setting]
    else:
        end = next((i for i in headers if i > start), len(lines))
        kept = [line for line in lines[start + 1:end]
                if line.partition("=")[0].strip() != option]
        lines[start + 1:end] = [setting, *kept]
    _write_private(path, "\n".join(lines).strip("\n") + "\n")


def save_key(name: str, value: str) -> None:
    path = keys_path()
    load_key(name)  # refuses a file other users can read
    lines = path.read_text("utf-8").splitlines() if path.exists() else []
    lines = [line for line in lines if line.partition("=")[0].strip() != name]
    _write_private(path, "\n".join([*lines, f"{name}={value}"]) + "\n")


def _write_private(path: Path, text: str) -> None:
    """Replace the file in one go, so a crash can't leave half of it."""
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    draft = path.with_name(path.name + ".new")
    draft.unlink(missing_ok=True)
    with os.fdopen(os.open(draft, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w",
                   encoding="utf-8") as f:
        f.write(text)
    os.replace(draft, path)


def _settings(path: Path) -> dict:
    try:
        return tomllib.loads(path.read_text("utf-8")) if path.exists() else {}
    except tomllib.TOMLDecodeError as e:
        raise ConfigError(f"{path} isn't valid: {e}") from e


def _check_address(address: str, name: str) -> None:
    url = urlsplit(address)
    local = url.hostname in ("localhost", "127.0.0.1", "::1")
    if url.scheme != "https" and not (url.scheme == "http" and local):
        raise ConfigError(f"{name} must start with https://")


def _section(name: str, path: Path) -> dict:
    section = dict(_settings(path).get(name, {}))
    if any("key" in option and option != "key_env" for option in section):
        raise ConfigError(f"Don't keep API keys in {path}. Put it in "
                          f"{keys_path()}, and use key_env to name it.")
    return section


def load_voice_model(path: Path | None = None) -> VoiceConfig:
    path = path or config_path()
    try:
        return VoiceConfig(**_section("voice", path))
    except TypeError as e:
        raise ConfigError(f"Check [voice] in {path}: {e}") from e


def load_action_model(path: Path | None = None) -> ModelConfig:
    path = path or config_path()
    section = _section("action", path)
    provider = section.pop("provider", None if "base_url" in section else "openai")
    if provider is not None and provider not in PRESETS:
        raise ConfigError(f"Unknown provider {provider!r}. Use {', '.join(PRESETS)}, "
                          "or set base_url, model and key_env.")
    merged = PRESETS.get(provider, {}) | section
    if provider and merged["model"] != PRESETS[provider]["model"] \
            and "reasoning_effort" not in section:
        merged.pop("reasoning_effort", None)  # the preset's value suits its own model
    try:
        config = ModelConfig(**merged)
    except TypeError as e:
        raise ConfigError(f"Check [action] in {path}: {e}") from e
    _check_address(config.base_url, "base_url")
    return config
