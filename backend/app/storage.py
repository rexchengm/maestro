from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from PIL import Image

from .models import Profile, Step, TemplateAsset


BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
TEMPLATE_DIR = DATA_DIR / "templates"
SCREENSHOT_DIR = DATA_DIR / "screenshots"
PROFILE_FILE = DATA_DIR / "profiles.json"
TEMPLATE_FILE = DATA_DIR / "templates.json"


def ensure_dirs() -> None:
    TEMPLATE_DIR.mkdir(parents=True, exist_ok=True)
    SCREENSHOT_DIR.mkdir(parents=True, exist_ok=True)
    DATA_DIR.mkdir(parents=True, exist_ok=True)


def default_profile() -> Profile:
    return Profile(
        name="Mac visual workflow",
        notes="Local screen automation workflow. Uses screenshots, image templates, coordinates, and keyboard/mouse simulation.",
        steps=[
            Step(name="Wait for page state", action="wait", value="1"),
            Step(name="Click visual target", action="click"),
        ],
    )


def load_profiles() -> list[Profile]:
    ensure_dirs()
    if not PROFILE_FILE.exists():
        profiles = [default_profile()]
        save_profiles(profiles)
        return profiles
    raw = json.loads(PROFILE_FILE.read_text(encoding="utf-8"))
    return [Profile.model_validate(item) for item in raw]


def save_profiles(profiles: list[Profile]) -> None:
    ensure_dirs()
    now = datetime.now().isoformat(timespec="seconds")
    for profile in profiles:
        profile.updated_at = now
    PROFILE_FILE.write_text(
        json.dumps([profile.model_dump() for profile in profiles], indent=2, ensure_ascii=False),
        encoding="utf-8",
    )


def get_profile(profile_id: str) -> Profile | None:
    for profile in load_profiles():
        if profile.id == profile_id:
            return profile
    return None


def upsert_profile(profile: Profile) -> Profile:
    profiles = load_profiles()
    for idx, existing in enumerate(profiles):
        if existing.id == profile.id:
            profiles[idx] = profile
            save_profiles(profiles)
            return profile
    profiles.append(profile)
    save_profiles(profiles)
    return profile


def delete_profile(profile_id: str) -> bool:
    profiles = load_profiles()
    remaining = [profile for profile in profiles if profile.id != profile_id]
    if len(remaining) == len(profiles):
        return False
    if not remaining:
        remaining = [default_profile()]
    save_profiles(remaining)
    return True


def load_templates() -> list[TemplateAsset]:
    ensure_dirs()
    if not TEMPLATE_FILE.exists():
        TEMPLATE_FILE.write_text("[]", encoding="utf-8")
    raw = json.loads(TEMPLATE_FILE.read_text(encoding="utf-8"))
    return [TemplateAsset.model_validate(item) for item in raw]


def save_templates(templates: list[TemplateAsset]) -> None:
    ensure_dirs()
    TEMPLATE_FILE.write_text(
        json.dumps([item.model_dump() for item in templates], indent=2, ensure_ascii=False),
        encoding="utf-8",
    )


def get_template(template_id: str) -> TemplateAsset | None:
    for item in load_templates():
        if item.id == template_id:
            return item
    return None


def template_path(template: TemplateAsset) -> Path:
    return TEMPLATE_DIR / template.filename


def add_template_from_image(name: str, image: Image.Image) -> TemplateAsset:
    ensure_dirs()
    width, height = image.size
    asset = TemplateAsset(name=name, filename="", width=width, height=height)
    asset.filename = f"{asset.id}.png"
    path = template_path(asset)
    image.save(path)
    templates = load_templates()
    templates.append(asset)
    save_templates(templates)
    return asset


def replace_all_profiles(profiles: list[Profile]) -> None:
    save_profiles(profiles)
