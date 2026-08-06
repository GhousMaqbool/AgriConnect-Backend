from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent

app = BASE_DIR / "ai_agent"

folders = [
    app,
    app / "services",
    app / "tools",
    app / "tools" / "dashboard",
    app / "tools" / "crop",
    app / "tools" / "weather",
    app / "tools" / "market",
    app / "tools" / "inquiry",
    app / "tools" / "chat",
    app / "tools" / "profile",
    app / "tools" / "notification",
    app / "utils",
    app / "tests",
]

files = [
    "__init__.py",
    "admin.py",
    "apps.py",
    "models.py",
    "views.py",
    "urls.py",
    "serializers.py",
    "gateway.py",
    "registry.py",
    "executor.py",
    "prompts.py",
    "memory.py",
    "exceptions.py",
    "constants.py",
]

service_files = [
    "__init__.py",
    "llm_service.py",
    "prompt_service.py",
    "memory_service.py",
]

tool_files = {
    "": [
        "__init__.py",
        "base.py",
    ],
    "dashboard": [
        "__init__.py",
        "summary_tool.py",
    ],
    "crop": [
        "__init__.py",
        "create_crop.py",
        "edit_crop.py",
        "delete_crop.py",
        "list_crop.py",
    ],
    "weather": [
        "__init__.py",
        "current_weather.py",
        "forecast.py",
    ],
    "market": [
        "__init__.py",
        "market_price.py",
    ],
    "inquiry": [
        "__init__.py",
        "list_inquiries.py",
        "reply_inquiry.py",
    ],
    "chat": [
        "__init__.py",
        "open_chat.py",
        "send_message.py",
    ],
    "profile": [
        "__init__.py",
        "view_profile.py",
        "update_profile.py",
    ],
    "notification": [
        "__init__.py",
        "read_notifications.py",
        "mark_read.py",
    ],
}

test_files = [
    "__init__.py",
]

print("Creating folders...")

for folder in folders:
    folder.mkdir(parents=True, exist_ok=True)

print("Creating app files...")

for file in files:
    (app / file).touch(exist_ok=True)

print("Creating services...")

for file in service_files:
    (app / "services" / file).touch(exist_ok=True)

print("Creating tools...")

for folder, names in tool_files.items():
    directory = app / "tools" / folder
    for name in names:
        (directory / name).touch(exist_ok=True)

print("Creating tests...")

for file in test_files:
    (app / "tests" / file).touch(exist_ok=True)

print("\n✅ AI Agent Architecture Created Successfully!")