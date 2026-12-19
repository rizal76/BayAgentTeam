"""Role files: YAML front matter plus a prompt body. Layers: pack > user library > built-in."""
from __future__ import annotations

from pathlib import Path

import yaml

from .config import ProjectConfig, _builtin
from .errors import ConfigError
from .models import Role

_LIST_KEYS = {"repo_kinds", "tools", "deny", "knowledge", "always_load", "skills"}


def layers(cfg: ProjectConfig) -> list[tuple[str, Path]]:
    return [
        ("pack", cfg.root / "roles"),
        ("library", Path.home() / ".bayagentteam/library/roles"),
        ("builtin", _builtin() / "roles"),
    ]


def _parse(path: Path) -> tuple[dict, str]:
    text = path.read_text()
    if not text.startswith("---"):
        raise ConfigError(f"{path}: role file must start with --- front matter")
    _, fm, body = text.split("---", 2)
    return (yaml.safe_load(fm) or {}), body.strip()


def _merge(parent: dict, parent_body: str, child: dict, child_body: str) -> tuple[dict, str]:
    out = dict(parent)
    for k, v in child.items():
        if k.startswith("+"):  # +knowledge appends to the parent's list
            out[k[1:]] = list(out.get(k[1:], [])) + list(v)
        elif k != "extends":
            out[k] = v
    return out, (parent_body + "\n\n" + child_body).strip()


def _find(name: str, ls: list[tuple[str, Path]], start: int) -> tuple[int, Path] | None:
    for i in range(start, len(ls)):
        p = ls[i][1] / f"{name}.md"
        if p.is_file():
            return i, p
    return None


def _resolve(name: str, ls, start: int, seen: tuple) -> tuple[dict, str, str]:
    hit = _find(name, ls, start)
    if not hit:
        raise ConfigError(f"role {name!r} not found")
    i, path = hit
    if (name, i) in seen:
        raise ConfigError(f"extends cycle: {' -> '.join(f'{n}@{ls[j][0]}' for n, j in seen)} -> {name}")
    fm, body = _parse(path)
    parent = fm.get("extends")
    if not parent:
        return fm, body, ls[i][0]
    # same name extends the next layer down, another name starts from the top again
    pfm, pbody, _ = _resolve(parent, ls, i + 1 if parent == name else 0, seen + ((name, i),))
    fm2, body2 = _merge(pfm, pbody, fm, body)
    return fm2, body2, ls[i][0]


def load_role(cfg: ProjectConfig, name: str) -> Role:
    fm, body, layer = _resolve(name, layers(cfg), 0, ())
    mem = fm.get("memory") or {}
    for k in _LIST_KEYS:
        fm[k] = list(fm.get(k) or [])
    try:
        return Role(
            name=fm.get("name", name), kind=fm["kind"], layer=layer, repo_kinds=fm["repo_kinds"],
            model=fm.get("model", cfg.settings.default_model), runtime=fm.get("runtime"), max_turns=fm.get("max_turns", cfg.limits.worker_max_turns),
            tools=fm["tools"], deny=fm["deny"],
            memory_read=mem.get("read", ["owner", "role", "project"]), memory_write=mem.get("write", ["role", "project"]),
            knowledge=fm["knowledge"], always_load=fm["always_load"], skills=fm["skills"], output=fm.get("output", "markdown"), prompt=body,
        )
    except KeyError as e:
        raise ConfigError(f"role {name!r}: missing {e}") from e


def list_role_names(cfg: ProjectConfig) -> list[str]:
    return sorted({p.stem for _, d in layers(cfg) if d.is_dir() for p in d.glob("*.md")})


SKILL_CAP = 24000


def find_skill(cfg: ProjectConfig, name: str) -> Path | None:
    """A skill is a folder with SKILL.md. Layers: pack > ~/.bayagentteam/library > the owner's own ~/.claude/skills."""
    for base in (cfg.root / "skills", Path.home() / ".bayagentteam/library/skills", Path.home() / ".claude/skills"):
        if (base / name / "SKILL.md").is_file():
            return (base / name).resolve()
    return None


def load_skills(cfg: ProjectConfig, role: Role) -> list[tuple[str, str, Path]]:
    """(name, body without front matter, folder) for each skill the role lists."""
    out = []
    for n in role.skills:
        d = find_skill(cfg, n)
        if not d:
            raise ConfigError(f"role {role.name!r}: skill {n!r} not found (looked in pack/skills, library/skills, ~/.claude/skills)")
        text = (d / "SKILL.md").read_text()
        body = text.split("---", 2)[2] if text.startswith("---") and text.count("---") >= 2 else text
        out.append((n, body.strip()[:SKILL_CAP], d))
    return out
