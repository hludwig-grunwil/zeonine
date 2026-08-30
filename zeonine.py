import discord
from discord.ext import commands, tasks
import asyncio
import json
import os
import re
import time
import platform
import subprocess
from datetime import datetime, timedelta, timezone

DISCORD_TOKEN = ""
RULES_CHANNEL_ID = 0

AI_PROVIDER = "mistral"
MISTRAL_API_KEY = ""
MISTRAL_AGENT_ID = ""
MISTRAL_AGENT_VERSION = 0
OPENAI_API_KEY = "YOUR_OPENAI_KEY"
OPENAI_MODEL = "gpt-4o"
GEMINI_API_KEY = "YOUR_GEMINI_KEY"
GEMINI_MODEL = "gemini-2.0-flash"
ZHIPU_API_KEY = "YOUR_ZHIPU_KEY"
ZHIPU_MODEL = "glm-4-flash"

ALLOW_IF_AI_FAILS = True
RULES_MAX_CHARS = 15000
MODERATOR_ROLE_IDS = []
ANTINUKE_THRESHOLD = 3
ANTINUKE_WINDOW = 15
DEFAULT_MUTE_DURATION = timedelta(minutes=60)
MAX_TIMEOUT = timedelta(days=28)
WARN_AUTO_MUTE = 3
WARN_AUTO_MUTE_DURATION = timedelta(minutes=60)
WARN_AUTO_BAN = 5

DATA_DIR = "./.zeonine"
TMP_DIR = os.path.join(DATA_DIR, "tmp")
DELETED_DIR = os.path.join(TMP_DIR, "deleted")
NO_CATEGORY_FOLDER = "_no_category"
CATEGORY_FILE = "_category.ztslo"
HACKBAN_FILE = os.path.join(DATA_DIR, "hackbans.json")
HACKBANS_SET_FILE = os.path.join(DATA_DIR, "hackbans_set.json")
WARNS_FILE = os.path.join(DATA_DIR, "warns.json")

RULES_TEXT = ""
HACKBANS = {}
HACKBANS_SET = set()
WARNS = {}
LOCKED_CHANNELS = set()
SOFT_LOCKED_CHANNELS = set()
SOFT_VOICE_CHANNELS = set()
RECENT_DELETIONS = []

DURATION_RE = re.compile(r"^(\d+)([sdmh])$", re.IGNORECASE)

os.makedirs(TMP_DIR, exist_ok=True)
os.makedirs(DELETED_DIR, exist_ok=True)

intents = discord.Intents.default()
intents.members = True
intents.message_content = True

bot = commands.Bot(command_prefix="-", intents=intents, help_command=None, case_insensitive=True)


def load_json(path, default):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def save_json(path, data):
    try:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
    except Exception:
        pass


def parse_duration(text):
    if text is None:
        return None
    m = DURATION_RE.match(str(text).strip())
    if not m:
        return None
    value = int(m.group(1))
    unit = m.group(2).lower()
    if unit == "s":
        return timedelta(seconds=value)
    if unit == "m":
        return timedelta(minutes=value)
    if unit == "h":
        return timedelta(hours=value)
    if unit == "d":
        return timedelta(days=value)
    return None


def format_duration(delta):
    total = int(delta.total_seconds())
    if total >= 86400 and total % 86400 == 0:
        return f"{total // 86400}d"
    if total >= 3600 and total % 3600 == 0:
        return f"{total // 3600}h"
    if total >= 60 and total % 60 == 0:
        return f"{total // 60}m"
    return f"{total}s"


def split_duration_and_reason(text):
    text = (text or "").strip()
    if not text:
        return None, ""
    parts = text.split()
    duration = parse_duration(parts[0])
    if duration is not None:
        return duration, " ".join(parts[1:]).strip()
    return None, text


def trim(text, limit):
    text = str(text)
    return text if len(text) <= limit else text[: limit - 3] + "..."


def error_embed(message):
    return discord.Embed(title="Zeonine Error", description=trim(message, 2000), color=discord.Color.red())


def timed_out_embed():
    return discord.Embed(title="Zeonine", description="Confirmation timed out. Action cancelled.", color=discord.Color.dark_grey())


def refusal_embed(reason, note):
    embed = discord.Embed(
        title="Zeonine AI refused this action",
        description="The reason was evaluated as invalid or as an abuse of moderator power.",
        color=discord.Color.red(),
    )
    embed.add_field(name="Reason given", value=trim(reason, 1000))
    embed.add_field(name="AI decision", value=trim(note or "No note provided.", 1000), inline=False)
    return embed


async def safe_edit(message, **kwargs):
    try:
        await message.edit(**kwargs)
    except Exception:
        pass


def sanitize_channel_name(name):
    cleaned = re.sub(r"[^a-zA-Z0-9_\-]", "-", str(name)).strip("-")
    return cleaned or "channel"


def category_folder_name(category):
    if category is None:
        return NO_CATEGORY_FOLDER
    cleaned = re.sub(r"[^a-zA-Z0-9_\-]", "-", str(category.name)).strip("-")
    cleaned = cleaned or "unnamed"
    return f"category-{cleaned}"


def category_folder_from_name(name):
    if not name:
        return NO_CATEGORY_FOLDER
    cleaned = re.sub(r"[^a-zA-Z0-9_\-]", "-", str(name)).strip("-")
    cleaned = cleaned or "unnamed"
    return f"category-{cleaned}"


def ztslo_path_for(channel):
    category = getattr(channel, "category", None)
    return os.path.join(TMP_DIR, category_folder_name(category), f"{sanitize_channel_name(channel.name)}.ztslo")


def category_ztslo_path_for(category):
    return os.path.join(TMP_DIR, category_folder_name(category), CATEGORY_FILE)


def deleted_ztslo_path_for(channel_name, category_name=None):
    folder = category_folder_from_name(category_name)
    return os.path.join(DELETED_DIR, folder, f"{sanitize_channel_name(channel_name)}.ztslo")


def deleted_category_ztslo_path_for(category_name):
    folder = category_folder_from_name(category_name)
    return os.path.join(DELETED_DIR, folder, CATEGORY_FILE)


def get_overwrites(channel):
    try:
        return channel.overwrites
    except Exception:
        if isinstance(channel, discord.Thread) and channel.parent:
            try:
                return channel.parent.overwrites
            except Exception:
                return {}
        return {}


def ztslo_bool(value):
    return "true" if value else "false"


def build_ztslo_content(channel):
    guild = channel.guild
    everyone = guild.default_role
    overwrites = get_overwrites(channel)
    everyone_overwrite = overwrites.get(everyone)
    is_public = True
    if everyone_overwrite is not None and everyone_overwrite.view_channel is False:
        is_public = False
    who_can_see = []
    if is_public:
        who_can_see.append("@everyone")
    for target, overwrite in overwrites.items():
        if overwrite is None:
            continue
        if overwrite.view_channel is True:
            if isinstance(target, discord.Role):
                if target == everyone:
                    continue
                who_can_see.append(f"role:{target.id}")
            elif isinstance(target, discord.Member):
                who_can_see.append(f"user:{target.id}")
    ch_type = channel.type
    is_voice = ch_type in (discord.ChannelType.voice, discord.ChannelType.stage_voice)
    is_thread = isinstance(channel, discord.Thread) or ch_type in (
        discord.ChannelType.public_thread,
        discord.ChannelType.private_thread,
        discord.ChannelType.news_thread,
    )
    is_announcement = ch_type == discord.ChannelType.news or ch_type == discord.ChannelType.news_thread
    is_category = ch_type == discord.ChannelType.category
    category = getattr(channel, "category", None)
    category_name = category.name if category else ""
    category_id = category.id if category else 0
    lines = [
        "zstlo.start",
        "}",
        f'define variable NAME as "{channel.name}"',
        f'define variable ID as "{channel.id}"',
        f'define variable IS_PUBLIC as "{ztslo_bool(is_public)}"',
        f'define variable WHO_CAN_SEE as "{",".join(who_can_see) if who_can_see else " "}"',
        f'define variable IS_RULE_CHANNEL as "{ztslo_bool(channel.id == RULES_CHANNEL_ID)}"',
        f'define variable IS_LOCKED_DOWN as "{ztslo_bool(channel.id in LOCKED_CHANNELS)}"',
        f'define variable IS_ANNOUCEMENT_CHANNEL as "{ztslo_bool(is_announcement)}"',
        f'define variable IS_THREAD_CHANNEL as "{ztslo_bool(is_thread)}"',
        f'define variable IS_SOFT_LOCKED as "{ztslo_bool(channel.id in SOFT_LOCKED_CHANNELS)}"',
        f'define variable IS_VOICE_CHAT as "{ztslo_bool(is_voice)}"',
        f'define variable IS_SOFT_VOICE_CHAT as "{ztslo_bool(channel.id in SOFT_VOICE_CHANNELS)}"',
        f'define variable IS_CATEGORY as "{ztslo_bool(is_category)}"',
        f'define variable CATEGORY_NAME as "{category_name}"',
        f'define variable CATEGORY_ID as "{category_id}"',
        "}",
        "ztslo.end",
    ]
    return "\n".join(lines) + "\n"


def write_ztslo(channel):
    try:
        path = ztslo_path_for(channel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(build_ztslo_content(channel))
    except Exception:
        pass


def write_category_ztslo(category):
    try:
        path = category_ztslo_path_for(category)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(build_ztslo_content(category))
    except Exception:
        pass


def read_ztslo(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            content = f.read()
    except Exception:
        return None
    data = {}
    for match in re.finditer(r'define variable ([A-Z_]+) as "([^"]*)"', content):
        data[match.group(1)] = match.group(2)
    return data


def build_overwrite_snapshot(channel):
    snapshot = {}
    try:
        for target, overwrite in get_overwrites(channel).items():
            key = f"role:{target.id}" if isinstance(target, discord.Role) else f"user:{target.id}"
            perms = {}
            for perm, value in overwrite:
                if value is not None:
                    perms[perm] = value
            snapshot[key] = perms
    except Exception:
        pass
    return snapshot


def rebuild_overwrites(guild, snapshot):
    overwrites = {}
    for key, perms in (snapshot or {}).items():
        try:
            kind, raw_id = key.split(":", 1)
            target = guild.get_role(int(raw_id)) if kind == "role" else guild.get_member(int(raw_id))
            if target is None:
                continue
            ow = discord.PermissionOverwrite()
            for perm, value in perms.items():
                setattr(ow, perm, value)
            overwrites[target] = ow
        except Exception:
            continue
    return overwrites


def is_moderator(member):
    if not isinstance(member, discord.Member):
        return False
    if member.bot:
        return False
    if member.guild_permissions.administrator:
        return True
    if member.guild_permissions.ban_members or member.guild_permissions.kick_members or member.guild_permissions.moderate_members:
        return True
    return any(role.id in MODERATOR_ROLE_IDS for role in member.roles)


def hierarchy_problem(ctx, member):
    if member.id == bot.user.id:
        return "Zeonine cannot moderate itself."
    if member.id == ctx.author.id:
        return "You cannot moderate yourself."
    if member.id == ctx.guild.owner_id:
        return "You cannot moderate the server owner."
    if ctx.author.id != ctx.guild.owner_id and member.top_role >= ctx.author.top_role:
        return "You cannot moderate a member with an equal or higher role."
    return None


def extract_text_from_response(response):
    if response is None:
        return None
    if isinstance(response, str):
        return response
    for attr in ("outputs", "entries", "messages"):
        outputs = getattr(response, attr, None)
        if outputs:
            parts = []
            for out in outputs:
                content = getattr(out, "content", None)
                if content is None and isinstance(out, dict):
                    content = out.get("content")
                if content is None:
                    continue
                if isinstance(content, list):
                    for chunk in content:
                        text = getattr(chunk, "text", None)
                        if text is None and isinstance(chunk, dict):
                            text = chunk.get("text")
                        if text:
                            parts.append(text)
                elif isinstance(content, str):
                    parts.append(content)
            if parts:
                return "\n".join(parts)
    if hasattr(response, "choices") and response.choices:
        msg = response.choices[0]
        content = getattr(msg, "message", None)
        if content is not None:
            text = getattr(content, "content", None)
            if text:
                return text
        text = getattr(msg, "text", None)
        if text:
            return text
    if hasattr(response, "text"):
        return response.text
    return None


def _get_mistral_client():
    try:
        from mistralai import Mistral
        return Mistral(api_key=MISTRAL_API_KEY)
    except ImportError:
        try:
            from mistralai.client import Mistral
            return Mistral(api_key=MISTRAL_API_KEY)
        except ImportError as e:
            raise ImportError("Could not import Mistral. Try running: pip install -U mistralai") from e


def _ai_call_mistral_agent(system_prompt, user_prompt):
    client = _get_mistral_client()
    combined = f"{system_prompt}\n\nUSER REQUEST:\n{user_prompt}"
    
    try:
        response = client.beta.conversations.start(
            agent_id=MISTRAL_AGENT_ID,
            agent_version=MISTRAL_AGENT_VERSION,
            inputs=[{"role": "user", "content": combined}],
            store=False,
        )
    except AttributeError:
        response = client.agents.complete(
            agent_id=MISTRAL_AGENT_ID,
            messages=[{"role": "user", "content": combined}],
        )
    return extract_text_from_response(response)


def _ai_call_mistral_model(system_prompt, user_prompt):
    client = _get_mistral_client()
    response = client.chat.complete(
        model="mistral-large-latest",
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
    )
    return extract_text_from_response(response)


def _ai_call_openai(system_prompt, user_prompt):
    from openai import OpenAI
    client = OpenAI(api_key=OPENAI_API_KEY)
    response = client.chat.completions.create(
        model=OPENAI_MODEL,
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        temperature=0.2,
    )
    return extract_text_from_response(response)


def _ai_call_gemini(system_prompt, user_prompt):
    from google import genai
    from google.genai import types
    client = genai.Client(api_key=GEMINI_API_KEY)
    response = client.models.generate_content(
        model=GEMINI_MODEL,
        contents=user_prompt,
        config=types.GenerateContentConfig(
            system_instruction=system_prompt,
            temperature=0.2,
        ),
    )
    return extract_text_from_response(response)


def _ai_call_zhipu(system_prompt, user_prompt):
    from zhipuai import ZhipuAI
    client = ZhipuAI(api_key=ZHIPU_API_KEY)
    response = client.chat.completions.create(
        model=ZHIPU_MODEL,
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        temperature=0.2,
    )
    return extract_text_from_response(response)


def _ai_call_sync(system_prompt, user_prompt):
    if AI_PROVIDER == "mistral":
        if MISTRAL_AGENT_ID:
            try:
                return _ai_call_mistral_agent(system_prompt, user_prompt)
            except Exception as agent_exc:
                print(f"Mistral Agent failed, falling back to model: {agent_exc}")
                return _ai_call_mistral_model(system_prompt, user_prompt)
        return _ai_call_mistral_model(system_prompt, user_prompt)
    if AI_PROVIDER == "openai":
        return _ai_call_openai(system_prompt, user_prompt)
    if AI_PROVIDER == "gemini":
        return _ai_call_gemini(system_prompt, user_prompt)
    if AI_PROVIDER == "zhipu":
        return _ai_call_zhipu(system_prompt, user_prompt)
    return None


async def ai_call(system_prompt, user_prompt):
    try:
        res = await asyncio.to_thread(_ai_call_sync, system_prompt, user_prompt)
        return res
    except Exception as exc:
        print(f"Zeonine AI error: {exc}")
        return f"ERROR: {exc}"


def extract_json(text):
    if not text:
        return None
    match = re.search(r"\{.*\}", text, re.DOTALL)
    if not match:
        return None
    try:
        return json.loads(match.group(0))
    except Exception:
        return None


AI_SYSTEM_TEMPLATE = (
    "You are Zeonine, an AI moderation assistant for a Discord server.\n"
    "You review the reason a moderator gave for a punishment.\n"
    "A valid reason must be clear, specific and legitimate, referencing a real rule violation or a serious behavior problem.\n"
    "You must refuse (approved = false) any reason that represents an abuse of moderator power: personal revenge, discrimination, harassment, jokes, empty or vague reasons, reasons unrelated to any rule violation, or excessive punishment for a trivial act.\n"
    "The server rules below are the source of truth. If no rules are provided, judge using common sense moderation standards.\n"
    "Respond ONLY with a JSON object with the keys \"approved\" (true or false), \"improved_reason\" (string) and \"note\" (string).\n"
    "improved_reason must be a concise professional rewrite of the reason, keeping the same meaning and language.\n"
    "note must be a short explanation of your decision.\n\n"
    "SERVER RULES:\n"
)


async def ai_review_reason(action, reason):
    system_prompt = AI_SYSTEM_TEMPLATE + (RULES_TEXT or "No rules defined for this server.")
    user_prompt = (
        f"Punishment: {action}\n"
        f"Reason given by the moderator: {reason}\n"
        "Respond with the JSON object only."
    )
    raw = await ai_call(system_prompt, user_prompt)
    if raw is None or (isinstance(raw, str) and raw.startswith("ERROR:")):
        return None
    data = extract_json(raw)
    if data is None:
        return None
    approved_raw = data.get("approved", False)
    approved = approved_raw is True or str(approved_raw).lower() in ("true", "yes", "1")
    improved = str(data.get("improved_reason") or "").strip() or reason
    note = str(data.get("note") or "").strip()
    return {"approved": approved, "improved_reason": improved, "note": note}


class AuthorView(discord.ui.View):
    def __init__(self, author, timeout=120):
        super().__init__(timeout=timeout)
        self.author = author
        self.result = None

    async def interaction_check(self, interaction):
        if interaction.user.id != self.author.id:
            await interaction.response.send_message("Only the moderator who invoked the command can answer.", ephemeral=True)
            return False
        return True


class ImproveView(AuthorView):
    def __init__(self, author):
        super().__init__(author, timeout=90)

    @discord.ui.button(label="Improve reason with AI", style=discord.ButtonStyle.primary)
    async def improve(self, interaction, button):
        self.result = "improve"
        await interaction.response.defer()
        self.stop()

    @discord.ui.button(label="Keep original reason", style=discord.ButtonStyle.secondary)
    async def keep(self, interaction, button):
        self.result = "keep"
        await interaction.response.defer()
        self.stop()


class ConfirmView(AuthorView):
    def __init__(self, author):
        super().__init__(author, timeout=120)

    @discord.ui.button(label="Confirm", style=discord.ButtonStyle.danger)
    async def confirm(self, interaction, button):
        self.result = True
        await interaction.response.defer()
        self.stop()

    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.secondary)
    async def cancel(self, interaction, button):
        self.result = False
        await interaction.response.defer()
        self.stop()


async def quick_confirm(ctx, title, description):
    embed = discord.Embed(title=title, description=description, color=discord.Color.orange())
    view = ConfirmView(ctx.author)
    message = await ctx.send(embed=embed, view=view)
    await view.wait()
    await safe_edit(message, view=None)
    return view.result is True


async def moderation_pipeline(ctx, action, target_description, reason, details, executor):
    step1 = discord.Embed(title="Zeonine - Moderation Action", color=discord.Color.gold())
    step1.add_field(name="Action", value=action, inline=True)
    step1.add_field(name="Target", value=target_description, inline=True)
    step1.add_field(name="Reason", value=trim(reason, 1000), inline=False)
    for name, value in (details or {}).items():
        step1.add_field(name=name, value=trim(value, 1000), inline=True)
    step1.set_footer(text="Do you want Zeonine AI to improve this reason?")
    improve_view = ImproveView(ctx.author)
    message = await ctx.send(embed=step1, view=improve_view)
    await improve_view.wait()
    await safe_edit(message, view=None)
    if improve_view.result is None:
        await safe_edit(message, embed=timed_out_embed())
        return

    checking = discord.Embed(title="Zeonine AI", description="Running AI check on the reason...", color=discord.Color.blurple())
    await safe_edit(message, embed=checking)

    review = await ai_review_reason(action, reason)
    final_reason = reason
    ai_note = ""

    if review is None:
        if not ALLOW_IF_AI_FAILS:
            await safe_edit(message, embed=refusal_embed(reason, "AI check failed and the policy requires the AI check. Action cancelled."))
            return
        ai_note = "AI unavailable, check skipped by policy."
    else:
        ai_note = review["note"] or "No note provided."
        if not review["approved"]:
            await safe_edit(message, embed=refusal_embed(reason, ai_note))
            return
        if improve_view.result == "improve":
            final_reason = review["improved_reason"]

    step2 = discord.Embed(title="Zeonine - Confirm Action", color=discord.Color.orange())
    step2.add_field(name="Action", value=action, inline=True)
    step2.add_field(name="Target", value=target_description, inline=True)
    step2.add_field(name="Final reason", value=trim(final_reason, 1000), inline=False)
    for name, value in (details or {}).items():
        step2.add_field(name=name, value=trim(value, 1000), inline=True)
    step2.add_field(name="AI note", value=trim(ai_note, 1000), inline=False)
    step2.set_footer(text="Confirm to execute this action.")
    confirm_view = ConfirmView(ctx.author)
    await safe_edit(message, embed=step2, view=confirm_view)
    await confirm_view.wait()
    await safe_edit(message, view=None)
    if confirm_view.result is not True:
        await safe_edit(message, embed=discord.Embed(title="Action cancelled", color=discord.Color.dark_grey()))
        return

    try:
        extra = await executor(final_reason)
    except discord.Forbidden:
        await safe_edit(message, embed=error_embed("Zeonine lacks the permissions to execute this action."))
        return
    except Exception as exc:
        await safe_edit(message, embed=error_embed(f"Action failed: {exc}"))
        return

    done = discord.Embed(title="Action executed", color=discord.Color.green())
    done.add_field(name="Action", value=action, inline=True)
    done.add_field(name="Target", value=target_description, inline=True)
    done.add_field(name="Reason", value=trim(final_reason, 1000), inline=False)
    if extra:
        done.add_field(name="Result", value=trim(extra, 1000), inline=False)
    await safe_edit(message, embed=done)


async def load_rules():
    global RULES_TEXT
    channel = bot.get_channel(RULES_CHANNEL_ID) if RULES_CHANNEL_ID else None
    if channel is None and RULES_CHANNEL_ID:
        try:
            channel = await bot.fetch_channel(RULES_CHANNEL_ID)
        except Exception:
            channel = None
    if channel is None or not hasattr(channel, "history"):
        RULES_TEXT = ""
        return
    chunks = []
    try:
        async for message in channel.history(limit=None, oldest_first=True):
            if message.content.strip():
                chunks.append(message.content.strip())
    except Exception:
        RULES_TEXT = ""
        return
    RULES_TEXT = "\n".join(chunks)[:RULES_MAX_CHARS]


async def find_deleter(guild, action):
    try:
        async for entry in guild.audit_logs(action=action, limit=5):
            delta = (datetime.now(timezone.utc) - entry.created_at).total_seconds()
            if 0 <= delta <= 60:
                return entry.user
    except Exception:
        pass
    return None


async def restore_channel_from_info(guild, info):
    data = read_ztslo(info["path"]) or {}
    name = info["name"]
    ch_type = info.get("type", "text")
    if "thread" in ch_type or (data.get("IS_THREAD_CHANNEL") == "true"):
        return None
    overwrites = rebuild_overwrites(guild, info.get("overwrites"))
    is_category = info.get("is_category", False) or "category" in ch_type
    if is_category:
        existing = discord.utils.get(guild.categories, name=name)
        if existing:
            return existing
        try:
            return await guild.create_category(name=name, overwrites=overwrites)
        except Exception:
            return None
    category = None
    category_name = info.get("category_name")
    if info.get("category_id"):
        category = guild.get_channel(info["category_id"])
    if category is None and category_name:
        category = discord.utils.get(guild.categories, name=category_name)
    try:
        if "voice" in ch_type or "stage" in ch_type:
            return await guild.create_voice_channel(name=name, overwrites=overwrites, category=category)
        ctype = discord.ChannelType.news if ch_type == "news" else discord.ChannelType.text
        try:
            return await guild.create_text_channel(name=name, topic=info.get("topic"), overwrites=overwrites, category=category, type=ctype)
        except Exception:
            return await guild.create_text_channel(name=name, topic=info.get("topic"), overwrites=overwrites, category=category)
    except Exception:
        return None


async def punish_nuker(guild, user_id):
    if user_id is None or user_id == bot.user.id:
        return
    member = guild.get_member(user_id)
    if member is None:
        return
    if member.id == guild.owner_id:
        return
    try:
        await guild.ban(member, reason="Zeonine antinuke: mass channel deletion detected")
        return
    except Exception:
        pass
    try:
        dangerous = []
        for role in member.roles:
            if role.is_assignable() and (
                role.permissions.administrator
                or role.permissions.manage_channels
                or role.permissions.manage_guild
                or role.permissions.ban_members
                or role.permissions.kick_members
                or role.permissions.manage_roles
            ):
                dangerous.append(role)
        if dangerous:
            await member.remove_roles(*dangerous, reason="Zeonine antinuke: stripping dangerous roles")
    except Exception:
        pass


async def notify_moderators(guild, title, description):
    embed = discord.Embed(title=title, description=trim(description, 4000), color=discord.Color.red())
    for member in list(guild.members):
        if is_moderator(member):
            try:
                await member.send(embed=embed)
            except Exception:
                pass


async def run_antinuke(guild, deletions):
    restored = []
    failed = []
    category_deletions = [d for d in deletions if d.get("is_category")]
    channel_deletions = [d for d in deletions if not d.get("is_category")]
    for info in category_deletions:
        created = await restore_channel_from_info(guild, info)
        if created is not None:
            if isinstance(created, discord.CategoryChannel):
                write_category_ztslo(created)
            else:
                write_ztslo(created)
            try:
                os.remove(info["path"])
            except Exception:
                pass
            restored.append(created.name)
        else:
            failed.append(info["name"])
    for info in channel_deletions:
        created = await restore_channel_from_info(guild, info)
        if created is not None:
            write_ztslo(created)
            try:
                os.remove(info["path"])
            except Exception:
                pass
            restored.append(created.name)
        else:
            failed.append(info["name"])
    deleter_ids = {d.get("deleter_id") for d in deletions if d.get("deleter_id")}
    for user_id in deleter_ids:
        await punish_nuker(guild, user_id)
    description = (
        f"Mass channel deletion detected in **{guild.name}**.\n"
        f"Deleted channels: {len(deletions)}\n"
        f"Restored: {', '.join(restored) if restored else 'none'}\n"
        f"Failed to restore: {', '.join(failed) if failed else 'none'}\n"
        f"Deleters detected: {', '.join(f'<@{uid}>' for uid in deleter_ids if uid) if deleter_ids else 'unknown'}"
    )
    await notify_moderators(guild, "Zeonine Antinuke Alert", description)


async def handle_channel_deletion(channel):
    name = channel.name
    is_category = channel.type == discord.ChannelType.category
    if is_category:
        category_name = name
        normal_path = category_ztslo_path_for(channel)
        deleted_path = deleted_category_ztslo_path_for(name)
    else:
        category = getattr(channel, "category", None)
        category_name = category.name if category else None
        normal_path = ztslo_path_for(channel)
        deleted_path = deleted_ztslo_path_for(name, category_name)
    if os.path.isfile(normal_path):
        try:
            os.makedirs(os.path.dirname(deleted_path), exist_ok=True)
            os.replace(normal_path, deleted_path)
        except Exception:
            pass
    else:
        try:
            os.makedirs(os.path.dirname(deleted_path), exist_ok=True)
            with open(deleted_path, "w", encoding="utf-8") as f:
                f.write(build_ztslo_content(channel))
        except Exception:
            pass
    is_thread = isinstance(channel, discord.Thread)
    action = discord.AuditLogAction.thread_delete if is_thread else discord.AuditLogAction.channel_delete
    deleter = await find_deleter(channel.guild, action)
    info = {
        "guild_id": channel.guild.id,
        "channel_id": channel.id,
        "name": name,
        "type": str(channel.type),
        "topic": getattr(channel, "topic", None),
        "category_id": getattr(channel, "category_id", None),
        "category_name": category_name,
        "is_category": is_category,
        "path": deleted_path,
        "time": time.time(),
        "deleter_id": deleter.id if deleter else None,
        "overwrites": build_overwrite_snapshot(channel),
    }
    now = time.time()
    RECENT_DELETIONS[:] = [d for d in RECENT_DELETIONS if d["time"] >= now - ANTINUKE_WINDOW]
    RECENT_DELETIONS.append(info)
    guild_deletions = [d for d in RECENT_DELETIONS if d["guild_id"] == channel.guild.id]
    if len(guild_deletions) >= ANTINUKE_THRESHOLD:
        ids = {id(d) for d in guild_deletions}
        RECENT_DELETIONS[:] = [d for d in RECENT_DELETIONS if id(d) not in ids]
        await run_antinuke(channel.guild, guild_deletions)


@tasks.loop(minutes=15)
async def rules_refresh_loop():
    await load_rules()


@tasks.loop(minutes=1)
async def warn_expiry_loop():
    now = time.time()
    changed = False
    for user_id, entries in list(WARNS.items()):
        active = [e for e in entries if e.get("expires", 0) > now]
        if len(active) != len(entries):
            changed = True
        if active:
            WARNS[user_id] = active
        else:
            WARNS.pop(user_id, None)
            changed = True
    if changed:
        save_json(WARNS_FILE, WARNS)


@tasks.loop(minutes=5)
async def dban_daemon():
    for user_id, entry in list(HACKBANS.items()):
        guild = bot.get_guild(entry.get("guild", 0))
        if guild is None:
            continue
        target = discord.Object(id=int(user_id))
        try:
            await guild.fetch_ban(target)
        except discord.NotFound:
            try:
                await guild.ban(target, reason=f"Zeonine dban daemon: {entry.get('reason', 'no reason')}")
            except Exception:
                pass
        except Exception:
            pass


@tasks.loop(minutes=5)
async def status_loop():
    statuses = [
        discord.CustomActivity(name="Moderating"),
        discord.Activity(type=discord.ActivityType.watching, name="the server"),
        discord.CustomActivity(name="Zeonine online"),
    ]
    for activity in statuses:
        try:
            await bot.change_presence(status=discord.Status.online, activity=activity)
        except Exception:
            try:
                await bot.change_presence(status=discord.Status.online, activity=discord.Game(name="Moderating"))
            except Exception:
                pass
        await asyncio.sleep(300)


@bot.event
async def on_ready():
    global HACKBANS, HACKBANS_SET, WARNS
    os.makedirs(TMP_DIR, exist_ok=True)
    os.makedirs(DELETED_DIR, exist_ok=True)
    HACKBANS = load_json(HACKBAN_FILE, {})
    HACKBANS_SET = set(load_json(HACKBANS_SET_FILE, []))
    WARNS = load_json(WARNS_FILE, {})
    try:
        await bot.change_presence(status=discord.Status.online, activity=discord.CustomActivity(name="Moderating"))
    except Exception:
        try:
            await bot.change_presence(status=discord.Status.online, activity=discord.Game(name="Moderating"))
        except Exception:
            pass
    for guild in bot.guilds:
        for category in guild.categories:
            write_category_ztslo(category)
        for channel in guild.channels:
            if isinstance(channel, discord.CategoryChannel):
                continue
            write_ztslo(channel)
        try:
            for thread in guild.threads:
                write_ztslo(thread)
        except Exception:
            pass
    await load_rules()
    if not rules_refresh_loop.is_running():
        rules_refresh_loop.start()
    if not warn_expiry_loop.is_running():
        warn_expiry_loop.start()
    if not dban_daemon.is_running():
        dban_daemon.start()
    if not status_loop.is_running():
        status_loop.start()
    print(f"Zeonine online as {bot.user} | AI provider: {AI_PROVIDER} | Rules chars: {len(RULES_TEXT)}")


@bot.event
async def on_guild_join(guild):
    for category in guild.categories:
        write_category_ztslo(category)
    for channel in guild.channels:
        if isinstance(channel, discord.CategoryChannel):
            continue
        write_ztslo(channel)


@bot.event
async def on_guild_channel_create(channel):
    if isinstance(channel, discord.CategoryChannel):
        write_category_ztslo(channel)
    else:
        write_ztslo(channel)


@bot.event
async def on_guild_channel_update(before, after):
    if isinstance(before, discord.CategoryChannel):
        old_path = category_ztslo_path_for(before)
    else:
        old_path = ztslo_path_for(before)
    if isinstance(after, discord.CategoryChannel):
        new_path = category_ztslo_path_for(after)
        write_category_ztslo(after)
    else:
        new_path = ztslo_path_for(after)
        write_ztslo(after)
    if old_path != new_path:
        try:
            if os.path.isfile(old_path):
                os.remove(old_path)
        except Exception:
            pass


@bot.event
async def on_guild_channel_delete(channel):
    await handle_channel_deletion(channel)


@bot.event
async def on_thread_create(thread):
    write_ztslo(thread)


@bot.event
async def on_thread_update(before, after):
    old_path = ztslo_path_for(before)
    new_path = ztslo_path_for(after)
    write_ztslo(after)
    if old_path != new_path:
        try:
            if os.path.isfile(old_path):
                os.remove(old_path)
        except Exception:
            pass


@bot.event
async def on_thread_delete(thread):
    await handle_channel_deletion(thread)


@bot.event
async def on_member_join(member):
    entry = HACKBANS.get(str(member.id))
    if entry is None:
        return
    reason = entry.get("reason", "no reason")
    try:
        await member.guild.ban(member, reason=f"Zeonine dban daemon: {reason}")
    except Exception:
        return
    try:
        await member.send(f"You have been instantly banned from {member.guild.name} by the Zeonine dban daemon. Reason: {reason}")
    except Exception:
        pass


@bot.event
async def on_command_error(ctx, error):
    if isinstance(error, commands.CommandNotFound):
        return
    if isinstance(error, commands.MissingPermissions):
        await ctx.send(embed=error_embed("You do not have permission to use this command."))
        return
    if isinstance(error, commands.BotMissingPermissions):
        await ctx.send(embed=error_embed("Zeonine is missing permissions: " + ", ".join(error.missing_permissions)))
        return
    if isinstance(error, commands.MissingRequiredArgument):
        await ctx.send(embed=error_embed(f"Missing argument: {error.param.name}"))
        return
    if isinstance(error, (commands.BadArgument, commands.MemberNotFound, commands.UserNotFound)):
        await ctx.send(embed=error_embed("Invalid argument. Could not find that user."))
        return
    if isinstance(error, commands.NoPrivateMessage):
        await ctx.send(embed=error_embed("This command can only be used inside a server."))
        return
    if isinstance(error, commands.CheckFailure):
        await ctx.send(embed=error_embed("You cannot use this command here."))
        return
    print(f"Zeonine command error: {error}")


@bot.command(name="ping")
async def ping_command(ctx):
    latency = round(bot.latency * 1000)
    embed = discord.Embed(title="Pong!", description=f"Gateway Latency: {latency}ms", color=discord.Color.green())
    await ctx.send(embed=embed)


@bot.command(name="osinfo")
async def osinfo_command(ctx):
    embed = discord.Embed(title="Zeonine - OS Info", color=discord.Color.dark_green())
    os_name = platform.system()
    os_release = platform.release()
    os_version = platform.version()
    arch = platform.machine()
    embed.add_field(name="OS", value=f"{os_name} {os_release}", inline=False)
    embed.add_field(name="Version", value=trim(os_version, 1024), inline=False)
    embed.add_field(name="Architecture", value=arch, inline=True)
    
    try:
        kernel = os.uname()
        embed.add_field(name="Kernel", value=kernel.release, inline=False)
    except AttributeError:
        embed.add_field(name="Kernel", value=os_release, inline=False)

    is_android = "ANDROID_DATA" in os.environ or "PREFIX" in os.environ and "com.termux" in os.environ.get("PREFIX", "")
    
    if is_android:
        build_key = "Unknown"
        try:
            build_key = subprocess.check_output(["getprop", "ro.build.fingerprint"], text=True, stderr=subprocess.DEVNULL).strip()
        except Exception:
            try:
                with open("/system/build.prop", "r", encoding="utf-8") as f:
                    for line in f:
                        if line.startswith("ro.build.fingerprint"):
                            build_key = line.split("=", 1)[1].strip()
                            break
            except Exception:
                pass
        embed.add_field(name="Android Build Key", value=trim(build_key, 1024), inline=False)
        
    await ctx.send(embed=embed)


@bot.command(name="mute")
@commands.guild_only()
@commands.has_permissions(moderate_members=True)
@commands.bot_has_permissions(moderate_members=True)
async def mute_command(ctx, member: discord.Member, *, args: str = ""):
    problem = hierarchy_problem(ctx, member)
    if problem:
        await ctx.send(embed=error_embed(problem))
        return
    duration, reason = split_duration_and_reason(args)
    if duration is None:
        duration = DEFAULT_MUTE_DURATION
    if duration > MAX_TIMEOUT:
        duration = MAX_TIMEOUT
    if not reason:
        await ctx.send(embed=error_embed("A reason is required. Usage: -mute <user> [duration s/m/h/d] <reason>"))
        return
    until = datetime.now(timezone.utc) + duration
    details = {"Duration": format_duration(duration), "Until": f"<t:{int(until.timestamp())}:F>"}

    async def executor(final_reason):
        await member.edit(timed_out_until=until, reason=f"Zeonine mute by {ctx.author}: {final_reason}")
        try:
            await member.send(f"You have been muted in {ctx.guild.name} for {format_duration(duration)}. Reason: {final_reason}")
        except Exception:
            pass
        return None

    await moderation_pipeline(ctx, "mute", member.mention, reason, details, executor)


@bot.command(name="unmute")
@commands.guild_only()
@commands.has_permissions(moderate_members=True)
@commands.bot_has_permissions(moderate_members=True)
async def unmute_command(ctx, member: discord.Member):
    if not member.is_timed_out():
        await ctx.send(embed=error_embed("That member is not muted."))
        return
    await member.edit(timed_out_until=None, reason=f"Zeonine unmute by {ctx.author}")
    await ctx.send(embed=discord.Embed(title="Member unmuted", description=member.mention, color=discord.Color.green()))


@bot.command(name="vmute")
@commands.guild_only()
@commands.has_permissions(mute_members=True)
@commands.bot_has_permissions(mute_members=True)
async def vmute_command(ctx, member: discord.Member, *, reason: str = ""):
    if not member.voice:
        await ctx.send(embed=error_embed("That member is not in a voice channel."))
        return
    if not reason:
        await ctx.send(embed=error_embed("A reason is required. Usage: -vmute <user> <reason>"))
        return
    details = {"Scope": "voice mute"}

    async def executor(final_reason):
        await member.edit(mute=True, reason=f"Zeonine vmute by {ctx.author}: {final_reason}")
        return None

    await moderation_pipeline(ctx, "vmute", member.mention, reason, details, executor)


@bot.command(name="unvmute")
@commands.guild_only()
@commands.has_permissions(mute_members=True)
@commands.bot_has_permissions(mute_members=True)
async def unvmute_command(ctx, member: discord.Member):
    if not member.voice or not member.voice.mute:
        await ctx.send(embed=error_embed("That member is not voice muted."))
        return
    await member.edit(mute=False, reason=f"Zeonine unvmute by {ctx.author}")
    await ctx.send(embed=discord.Embed(title="Member unmuted", description=member.mention, color=discord.Color.green()))


@bot.command(name="deafen")
@commands.guild_only()
@commands.has_permissions(deafen_members=True)
@commands.bot_has_permissions(deafen_members=True)
async def deafen_command(ctx, member: discord.Member, *, reason: str = ""):
    if not member.voice:
        await ctx.send(embed=error_embed("That member is not in a voice channel."))
        return
    if not reason:
        await ctx.send(embed=error_embed("A reason is required. Usage: -deafen <user> <reason>"))
        return
    details = {"Scope": "voice deafen"}

    async def executor(final_reason):
        await member.edit(deafen=True, reason=f"Zeonine deafen by {ctx.author}: {final_reason}")
        return None

    await moderation_pipeline(ctx, "deafen", member.mention, reason, details, executor)


@bot.command(name="undeafen")
@commands.guild_only()
@commands.has_permissions(deafen_members=True)
@commands.bot_has_permissions(deafen_members=True)
async def undeafen_command(ctx, member: discord.Member):
    if not member.voice or not member.voice.deaf:
        await ctx.send(embed=error_embed("That member is not deafened."))
        return
    await member.edit(deafen=False, reason=f"Zeonine undeafen by {ctx.author}")
    await ctx.send(embed=discord.Embed(title="Member undeafened", description=member.mention, color=discord.Color.green()))


@bot.command(name="ban")
@commands.guild_only()
@commands.has_permissions(ban_members=True)
@commands.bot_has_permissions(ban_members=True)
async def ban_command(ctx, user: discord.User, *, reason: str = ""):
    if user.id == bot.user.id:
        await ctx.send(embed=error_embed("Zeonine cannot ban itself."))
        return
    member = ctx.guild.get_member(user.id)
    if member is not None:
        problem = hierarchy_problem(ctx, member)
        if problem:
            await ctx.send(embed=error_embed(problem))
            return
    if not reason:
        await ctx.send(embed=error_embed("A reason is required. Usage: -ban <user> <reason>"))
        return
    details = {"Scope": "permanent ban"}

    async def executor(final_reason):
        try:
            await user.send(f"You have been banned from {ctx.guild.name}. Reason: {final_reason}")
        except Exception:
            pass
        await ctx.guild.ban(user, reason=f"Zeonine ban by {ctx.author}: {final_reason}")
        return None

    await moderation_pipeline(ctx, "ban", f"{user.mention} ({user.id})", reason, details, executor)


@bot.command(name="unban")
@commands.guild_only()
@commands.has_permissions(ban_members=True)
@commands.bot_has_permissions(ban_members=True)
async def unban_command(ctx, user: discord.User):
    try:
        await ctx.guild.unban(user, reason=f"Zeonine unban by {ctx.author}")
        await ctx.send(embed=discord.Embed(title="User unbanned", description=f"{user.mention} has been unbanned.", color=discord.Color.green()))
    except discord.NotFound:
        await ctx.send(embed=error_embed("That user is not banned."))
    except discord.Forbidden:
        await ctx.send(embed=error_embed("Zeonine lacks permission to unban."))


@bot.command(name="hackban")
@commands.guild_only()
@commands.has_permissions(ban_members=True)
@commands.bot_has_permissions(ban_members=True)
async def hackban_command(ctx, user_id: int, *, reason: str = ""):
    if user_id == bot.user.id:
        await ctx.send(embed=error_embed("Zeonine cannot hackban itself."))
        return
    member = ctx.guild.get_member(user_id)
    if member is not None:
        await ctx.send(embed=error_embed("User is already in the server. Use -ban or -dban instead."))
        return
    if not reason:
        await ctx.send(embed=error_embed("A reason is required. Usage: -hackban <user_id> <reason>"))
        return
    details = {"Scope": "preemptive ban"}

    async def executor(final_reason):
        target = discord.Object(id=user_id)
        await ctx.guild.ban(target, reason=f"Zeonine hackban by {ctx.author}: {final_reason}")
        HACKBANS_SET.add(str(user_id))
        save_json(HACKBANS_SET_FILE, list(HACKBANS_SET))
        return "User has been preemptively banned before entering."

    await moderation_pipeline(ctx, "hackban", f"ID: {user_id}", reason, details, executor)


@bot.command(name="dban")
@commands.guild_only()
@commands.has_permissions(ban_members=True)
@commands.bot_has_permissions(ban_members=True)
async def dban_command(ctx, user: discord.User, *, reason: str = ""):
    if user.id == bot.user.id:
        await ctx.send(embed=error_embed("Zeonine cannot dban itself."))
        return
    member = ctx.guild.get_member(user.id)
    if member is not None:
        problem = hierarchy_problem(ctx, member)
        if problem:
            await ctx.send(embed=error_embed(problem))
            return
    if not reason:
        await ctx.send(embed=error_embed("A reason is required. Usage: -dban <user/id> <reason>"))
        return
    details = {"Daemon": "active", "On rejoin": "instant ban"}

    async def executor(final_reason):
        try:
            await user.send(f"You have been daemon banned from {ctx.guild.name}. The Zeonine daemon will ban you instantly if you rejoin. Reason: {final_reason}")
        except Exception:
            pass
        await ctx.guild.ban(user, reason=f"Zeonine dban by {ctx.author}: {final_reason}")
        HACKBANS[str(user.id)] = {
            "reason": final_reason,
            "moderator": ctx.author.id,
            "guild": ctx.guild.id,
            "timestamp": time.time(),
        }
        save_json(HACKBAN_FILE, HACKBANS)
        return "Daemon ban is active. The user will be banned instantly on any rejoin attempt and re-banned if anyone removes the ban."

    await moderation_pipeline(ctx, "dban", f"{user.mention} ({user.id})", reason, details, executor)


@bot.command(name="undban")
@commands.guild_only()
@commands.has_permissions(ban_members=True)
@commands.bot_has_permissions(ban_members=True)
async def undban_command(ctx, user: discord.User):
    if str(user.id) not in HACKBANS:
        await ctx.send(embed=error_embed("That user has no active daemon ban."))
        return
    HACKBANS.pop(str(user.id), None)
    save_json(HACKBAN_FILE, HACKBANS)
    try:
        await ctx.guild.unban(user, reason=f"Zeonine undban by {ctx.author}")
    except Exception:
        pass
    await ctx.send(embed=discord.Embed(title="Daemon ban removed", description=f"The daemon for {user.mention} was deactivated and the ban lifted.", color=discord.Color.green()))


@bot.command(name="banlist")
@commands.guild_only()
@commands.has_permissions(ban_members=True)
async def banlist_command(ctx):
    try:
        bans = [entry async for entry in ctx.guild.bans(limit=1000)]
    except discord.Forbidden:
        await ctx.send(embed=error_embed("I do not have permission to view bans."))
        return
    except Exception as e:
        await ctx.send(embed=error_embed(f"Failed to fetch ban list: {e}"))
        return
        
    if not bans:
        await ctx.send(embed=discord.Embed(description="No active bans in this server.", color=discord.Color.blurple()))
        return
        
    embed = discord.Embed(title=f"Ban List ({len(bans)})", color=discord.Color.dark_red())
    for i, entry in enumerate(bans[:15], 1):
        embed.add_field(
            name=f"{entry.user.name} ({entry.user.id})",
            value=f"Reason: {trim(entry.reason or 'No reason provided', 300)}",
            inline=False
        )
    if len(bans) > 15:
        embed.set_footer(text=f"Showing 15 of {len(bans)} bans.")
    await ctx.send(embed=embed)


@bot.command(name="hackbanlist")
@commands.guild_only()
@commands.has_permissions(ban_members=True)
async def hackbanlist_command(ctx):
    if not HACKBANS_SET:
        await ctx.send(embed=discord.Embed(description="No hackbanned users.", color=discord.Color.blurple()))
        return
    embed = discord.Embed(title=f"Hackban List ({len(HACKBANS_SET)})", color=discord.Color.dark_red())
    for i, uid in enumerate(list(HACKBANS_SET)[:15], 1):
        embed.add_field(name=f"ID: {uid}", value="Preemptive ban", inline=False)
    if len(HACKBANS_SET) > 15:
        embed.set_footer(text=f"Showing 15 of {len(HACKBANS_SET)} hackbans.")
    await ctx.send(embed=embed)


@bot.command(name="dbanlist")
@commands.guild_only()
@commands.has_permissions(ban_members=True)
async def dbanlist_command(ctx):
    if not HACKBANS:
        await ctx.send(embed=discord.Embed(description="No active daemon bans.", color=discord.Color.blurple()))
        return
    embed = discord.Embed(title=f"Daemon Ban List ({len(HACKBANS)})", color=discord.Color.dark_red())
    for user_id, entry in list(HACKBANS.items())[:15]:
        embed.add_field(
            name=f"<@{user_id}> ({user_id})",
            value=f"Reason: {trim(entry.get('reason', ''), 300)}\nBy: <@{entry.get('moderator')}>",
            inline=False,
        )
    if len(HACKBANS) > 15:
        embed.set_footer(text=f"Showing 15 of {len(HACKBANS)} daemon bans.")
    await ctx.send(embed=embed)


@bot.command(name="kick")
@commands.guild_only()
@commands.has_permissions(kick_members=True)
@commands.bot_has_permissions(kick_members=True)
async def kick_command(ctx, member: discord.Member, *, reason: str = ""):
    problem = hierarchy_problem(ctx, member)
    if problem:
        await ctx.send(embed=error_embed(problem))
        return
    if not reason:
        await ctx.send(embed=error_embed("A reason is required. Usage: -kick <user> <reason>"))
        return
    details = {"Scope": "kick"}

    async def executor(final_reason):
        try:
            await member.send(f"You have been kicked from {ctx.guild.name}. Reason: {final_reason}")
        except Exception:
            pass
        await member.kick(reason=f"Zeonine kick by {ctx.author}: {final_reason}")
        return None

    await moderation_pipeline(ctx, "kick", member.mention, reason, details, executor)


@bot.command(name="warn")
@commands.guild_only()
@commands.has_permissions(moderate_members=True)
async def warn_command(ctx, member: discord.Member, *, args: str = ""):
    problem = hierarchy_problem(ctx, member)
    if problem:
        await ctx.send(embed=error_embed(problem))
        return
    parts = args.split()
    if len(parts) < 3:
        await ctx.send(embed=error_embed("Usage: -warn <user> <reason> <number> <duration s/m/h/d>"))
        return
    duration = parse_duration(parts[-1])
    if duration is None:
        await ctx.send(embed=error_embed("Invalid duration. Use a number followed by s (seconds), m (minutes), h (hours) or d (days), like 30m, 2h or 7d."))
        return
    try:
        amount = int(parts[-2])
    except ValueError:
        await ctx.send(embed=error_embed("Invalid warning number. Usage: -warn <user> <reason> <number> <duration s/m/h/d>"))
        return
    if amount < 1:
        await ctx.send(embed=error_embed("The warning number must be at least 1."))
        return
    reason = " ".join(parts[:-2]).strip()
    if not reason:
        await ctx.send(embed=error_embed("A reason is required. Usage: -warn <user> <reason> <number> <duration s/m/h/d>"))
        return
    details = {"Warnings": f"+{amount}", "Expires in": format_duration(duration)}

    async def executor(final_reason):
        entries = WARNS.setdefault(str(member.id), [])
        expires = time.time() + duration.total_seconds()
        for _ in range(amount):
            entries.append({"reason": final_reason, "expires": expires, "moderator": ctx.author.id, "guild": ctx.guild.id, "issued": time.time()})
        save_json(WARNS_FILE, WARNS)
        active = [e for e in entries if e.get("expires", 0) > time.time()]
        count = len(active)
        try:
            await member.send(f"You received {amount} warning(s) in {ctx.guild.name}. Active warnings: {count}. Reason: {final_reason}")
        except Exception:
            pass
        notes = []
        if count >= WARN_AUTO_BAN:
            try:
                await member.ban(reason=f"Zeonine auto-ban: {count} active warnings. Last reason: {final_reason}")
                notes.append(f"Automatic ban applied ({count} active warnings).")
            except Exception:
                notes.append("Automatic ban failed (missing permissions).")
        elif count >= WARN_AUTO_MUTE:
            try:
                until = datetime.now(timezone.utc) + WARN_AUTO_MUTE_DURATION
                await member.edit(timed_out_until=until, reason=f"Zeonine auto-mute: {count} active warnings")
                notes.append(f"Automatic mute applied for {format_duration(WARN_AUTO_MUTE_DURATION)} ({count} active warnings).")
            except Exception:
                notes.append("Automatic mute failed (missing permissions).")
        result = f"Warnings issued: {amount}. Active total: {count}."
        if notes:
            result += " " + " ".join(notes)
        return result

    await moderation_pipeline(ctx, "warn", member.mention, reason, details, executor)


@bot.command(name="warns")
@commands.guild_only()
@commands.has_permissions(moderate_members=True)
async def warns_command(ctx, member: discord.Member):
    now = time.time()
    entries = [e for e in WARNS.get(str(member.id), []) if e.get("expires", 0) > now]
    if not entries:
        await ctx.send(embed=discord.Embed(description=f"{member.mention} has no active warnings.", color=discord.Color.blurple()))
        return
    embed = discord.Embed(title=f"Active warnings for {member.display_name}", color=discord.Color.orange())
    for i, entry in enumerate(entries[:10], 1):
        remaining = timedelta(seconds=entry["expires"] - now)
        embed.add_field(
            name=f"Warning #{i}",
            value=f"Reason: {trim(entry['reason'], 300)}\nExpires in: {format_duration(remaining)}\nIssued by: <@{entry['moderator']}>",
            inline=False,
        )
    await ctx.send(embed=embed)


@bot.command(name="clearwarns")
@commands.guild_only()
@commands.has_permissions(moderate_members=True)
async def clearwarns_command(ctx, member: discord.Member):
    WARNS.pop(str(member.id), None)
    save_json(WARNS_FILE, WARNS)
    await ctx.send(embed=discord.Embed(title="Warnings cleared", description=f"All warnings for {member.mention} were removed.", color=discord.Color.green()))


@bot.command(name="purge")
@commands.guild_only()
@commands.has_permissions(manage_messages=True)
@commands.bot_has_permissions(manage_messages=True, read_message_history=True)
async def purge_command(ctx, amount: int, member: discord.Member = None):
    if amount < 1 or amount > 500:
        await ctx.send(embed=error_embed("Amount must be between 1 and 500."))
        return
    target = f" from {member.mention}" if member else ""
    confirmed = await quick_confirm(ctx, "Zeonine - Purge Confirmation", f"Delete up to {amount} messages{target} in {ctx.channel.mention}?")
    if not confirmed:
        await ctx.send(embed=discord.Embed(title="Action cancelled", color=discord.Color.dark_grey()))
        return

    def check(message):
        return member is None or message.author.id == member.id

    deleted = await ctx.channel.purge(limit=amount, check=check, before=ctx.message)
    try:
        await ctx.message.delete()
    except Exception:
        pass
    await ctx.send(embed=discord.Embed(title="Purge complete", description=f"Deleted {len(deleted)} messages.", color=discord.Color.green()), delete_after=6)


@bot.command(name="nuke")
@commands.guild_only()
@commands.has_permissions(manage_channels=True)
@commands.bot_has_permissions(manage_channels=True)
async def nuke_command(ctx):
    confirmed = await quick_confirm(ctx, "Zeonine - Nuke Confirmation", f"Are you sure you want to nuke {ctx.channel.mention}? All messages will be deleted.")
    if not confirmed:
        await ctx.send(embed=discord.Embed(title="Action cancelled", color=discord.Color.dark_grey()))
        return
    pos = ctx.channel.position
    new_channel = await ctx.channel.clone(reason=f"Zeonine nuke by {ctx.author}")
    await ctx.channel.delete(reason=f"Zeonine nuke by {ctx.author}")
    await new_channel.edit(position=pos, sync_permissions=True)
    await new_channel.send(embed=discord.Embed(title="Channel Nuked", description="This channel has been nuked.", color=discord.Color.green()))


@bot.command(name="lockdown")
@commands.guild_only()
@commands.has_permissions(manage_channels=True)
@commands.bot_has_permissions(manage_channels=True)
async def lockdown_command(ctx, channel: discord.TextChannel = None):
    channel = channel or ctx.channel
    confirmed = await quick_confirm(ctx, "Zeonine - Lockdown Confirmation", f"Lock {channel.mention}? Nobody will be able to send messages.")
    if not confirmed:
        await ctx.send(embed=discord.Embed(title="Action cancelled", color=discord.Color.dark_grey()))
        return
    overwrite = channel.overwrites_for(ctx.guild.default_role)
    overwrite.send_messages = False
    overwrite.add_reactions = False
    await channel.set_permissions(ctx.guild.default_role, overwrite=overwrite, reason=f"Zeonine lockdown by {ctx.author}")
    LOCKED_CHANNELS.add(channel.id)
    write_ztslo(channel)
    await ctx.send(embed=discord.Embed(title="Channel locked", description=f"{channel.mention} is now locked down.", color=discord.Color.red()))


@bot.command(name="unlock")
@commands.guild_only()
@commands.has_permissions(manage_channels=True)
@commands.bot_has_permissions(manage_channels=True)
async def unlock_command(ctx, channel: discord.TextChannel = None):
    channel = channel or ctx.channel
    overwrite = channel.overwrites_for(ctx.guild.default_role)
    overwrite.send_messages = None
    overwrite.add_reactions = None
    await channel.set_permissions(ctx.guild.default_role, overwrite=overwrite, reason=f"Zeonine unlock by {ctx.author}")
    LOCKED_CHANNELS.discard(channel.id)
    write_ztslo(channel)
    await ctx.send(embed=discord.Embed(title="Channel unlocked", description=f"{channel.mention} is now open.", color=discord.Color.green()))


@bot.command(name="lockall")
@commands.guild_only()
@commands.has_permissions(manage_channels=True)
@commands.bot_has_permissions(manage_channels=True)
async def lockall_command(ctx):
    confirmed = await quick_confirm(ctx, "Zeonine - Lockdown Confirmation", "Lock all text channels? Nobody will be able to send messages.")
    if not confirmed:
        await ctx.send(embed=discord.Embed(title="Action cancelled", color=discord.Color.dark_grey()))
        return
    count = 0
    for channel in ctx.guild.text_channels:
        overwrite = channel.overwrites_for(ctx.guild.default_role)
        if overwrite.send_messages is not False:
            overwrite.send_messages = False
            overwrite.add_reactions = False
            await channel.set_permissions(ctx.guild.default_role, overwrite=overwrite, reason=f"Zeonine lockall by {ctx.author}")
            LOCKED_CHANNELS.add(channel.id)
            write_ztslo(channel)
            count += 1
    await ctx.send(embed=discord.Embed(title="Channels locked", description=f"Locked {count} text channels.", color=discord.Color.red()))


@bot.command(name="unlockall")
@commands.guild_only()
@commands.has_permissions(manage_channels=True)
@commands.bot_has_permissions(manage_channels=True)
async def unlockall_command(ctx):
    confirmed = await quick_confirm(ctx, "Zeonine - Unlock Confirmation", "Unlock all text channels?")
    if not confirmed:
        await ctx.send(embed=discord.Embed(title="Action cancelled", color=discord.Color.dark_grey()))
        return
    count = 0
    for channel in ctx.guild.text_channels:
        overwrite = channel.overwrites_for(ctx.guild.default_role)
        if overwrite.send_messages is False:
            overwrite.send_messages = None
            overwrite.add_reactions = None
            await channel.set_permissions(ctx.guild.default_role, overwrite=overwrite, reason=f"Zeonine unlockall by {ctx.author}")
            LOCKED_CHANNELS.discard(channel.id)
            write_ztslo(channel)
            count += 1
    await ctx.send(embed=discord.Embed(title="Channels unlocked", description=f"Unlocked {count} text channels.", color=discord.Color.green()))


@bot.command(name="softlock")
@commands.guild_only()
@commands.has_permissions(manage_channels=True)
@commands.bot_has_permissions(manage_channels=True)
async def softlock_command(ctx, channel: discord.TextChannel = None):
    channel = channel or ctx.channel
    confirmed = await quick_confirm(ctx, "Zeonine - Softlock Confirmation", f"Softlock {channel.mention}? Attachments and thread creation will be disabled.")
    if not confirmed:
        await ctx.send(embed=discord.Embed(title="Action cancelled", color=discord.Color.dark_grey()))
        return
    overwrite = channel.overwrites_for(ctx.guild.default_role)
    overwrite.attach_files = False
    overwrite.create_public_threads = False
    overwrite.create_private_threads = False
    await channel.set_permissions(ctx.guild.default_role, overwrite=overwrite, reason=f"Zeonine softlock by {ctx.author}")
    SOFT_LOCKED_CHANNELS.add(channel.id)
    write_ztslo(channel)
    await ctx.send(embed=discord.Embed(title="Channel softlocked", description=f"Attachments and threads disabled in {channel.mention}.", color=discord.Color.orange()))


@bot.command(name="softunlock")
@commands.guild_only()
@commands.has_permissions(manage_channels=True)
@commands.bot_has_permissions(manage_channels=True)
async def softunlock_command(ctx, channel: discord.TextChannel = None):
    channel = channel or ctx.channel
    overwrite = channel.overwrites_for(ctx.guild.default_role)
    overwrite.attach_files = None
    overwrite.create_public_threads = None
    overwrite.create_private_threads = None
    await channel.set_permissions(ctx.guild.default_role, overwrite=overwrite, reason=f"Zeonine softunlock by {ctx.author}")
    SOFT_LOCKED_CHANNELS.discard(channel.id)
    write_ztslo(channel)
    await ctx.send(embed=discord.Embed(title="Channel softunlocked", description=f"{channel.mention} back to normal.", color=discord.Color.green()))


@bot.command(name="slowmode")
@commands.guild_only()
@commands.has_permissions(manage_channels=True)
@commands.bot_has_permissions(manage_channels=True)
async def slowmode_command(ctx, seconds: int, channel: discord.TextChannel = None):
    channel = channel or ctx.channel
    if seconds < 0 or seconds > 21600:
        await ctx.send(embed=error_embed("Slowmode must be between 0 and 21600 seconds."))
        return
    await channel.edit(slowmode_delay=seconds, reason=f"Zeonine slowmode by {ctx.author}")
    write_ztslo(channel)
    await ctx.send(embed=discord.Embed(title="Slowmode updated", description=f"{channel.mention} slowmode set to {seconds}s.", color=discord.Color.green()))


@bot.command(name="addrole")
@commands.guild_only()
@commands.has_permissions(manage_roles=True)
@commands.bot_has_permissions(manage_roles=True)
async def addrole_command(ctx, member: discord.Member, role: discord.Role, *, reason: str = ""):
    if role in member.roles:
        await ctx.send(embed=error_embed("That member already has that role."))
        return
    if ctx.author.id != ctx.guild.owner_id and role >= ctx.author.top_role:
        await ctx.send(embed=error_embed("You cannot assign a role with an equal or higher position than your top role."))
        return
    if not reason:
        reason = "No reason provided"
    details = {"Role": role.name}

    async def executor(final_reason):
        await member.add_roles(role, reason=f"Zeonine addrole by {ctx.author}: {final_reason}")
        return None

    await moderation_pipeline(ctx, "addrole", member.mention, reason, details, executor)


@bot.command(name="removerole")
@commands.guild_only()
@commands.has_permissions(manage_roles=True)
@commands.bot_has_permissions(manage_roles=True)
async def removerole_command(ctx, member: discord.Member, role: discord.Role, *, reason: str = ""):
    if role not in member.roles:
        await ctx.send(embed=error_embed("That member does not have that role."))
        return
    if ctx.author.id != ctx.guild.owner_id and role >= ctx.author.top_role:
        await ctx.send(embed=error_embed("You cannot remove a role with an equal or higher position than your top role."))
        return
    if not reason:
        reason = "No reason provided"
    details = {"Role": role.name}

    async def executor(final_reason):
        await member.remove_roles(role, reason=f"Zeonine removerole by {ctx.author}: {final_reason}")
        return None

    await moderation_pipeline(ctx, "removerole", member.mention, reason, details, executor)


@bot.command(name="userinfo")
@commands.guild_only()
async def userinfo_command(ctx, member: discord.Member = None):
    member = member or ctx.author
    embed = discord.Embed(title=f"User Info - {member.display_name}", color=member.color)
    embed.set_thumbnail(url=member.display_avatar.url)
    embed.add_field(name="ID", value=member.id, inline=False)
    embed.add_field(name="Account Created", value=f"<t:{int(member.created_at.timestamp())}:F>", inline=True)
    embed.add_field(name="Joined Server", value=f"<t:{int(member.joined_at.timestamp())}:F>", inline=True)
    roles_list = [role.mention for role in member.roles if role != ctx.guild.default_role]
    embed.add_field(name=f"Roles ({len(roles_list)})", value=trim(", ".join(roles_list), 1024) if roles_list else "None", inline=False)
    await ctx.send(embed=embed)


@bot.command(name="serverinfo")
@commands.guild_only()
async def serverinfo_command(ctx):
    guild = ctx.guild
    embed = discord.Embed(title=f"Server Info - {guild.name}", color=discord.Color.blurple())
    if guild.icon:
        embed.set_thumbnail(url=guild.icon.url)
    embed.add_field(name="ID", value=guild.id, inline=False)
    embed.add_field(name="Owner", value=guild.owner.mention, inline=True)
    embed.add_field(name="Members", value=guild.member_count, inline=True)
    embed.add_field(name="Text Channels", value=len(guild.text_channels), inline=True)
    embed.add_field(name="Voice Channels", value=len(guild.voice_channels), inline=True)
    embed.add_field(name="Roles", value=len(guild.roles), inline=True)
    embed.add_field(name="Server Created", value=f"<t:{int(guild.created_at.timestamp())}:F>", inline=False)
    await ctx.send(embed=embed)


@bot.command(name="ruleschannel")
@commands.guild_only()
@commands.has_permissions(administrator=True)
async def ruleschannel_command(ctx, channel_id: int):
    global RULES_CHANNEL_ID
    RULES_CHANNEL_ID = channel_id
    await load_rules()
    channel = bot.get_channel(channel_id)
    if channel:
        write_ztslo(channel)
    await ctx.send(embed=discord.Embed(title="Rules channel updated", description=f"Rules channel set to <#{channel_id}>. Loaded {len(RULES_TEXT)} characters of rules.", color=discord.Color.green()))


@bot.command(name="reloadrules")
@commands.guild_only()
@commands.has_permissions(administrator=True)
async def reloadrules_command(ctx):
    await load_rules()
    await ctx.send(embed=discord.Embed(title="Rules reloaded", description=f"Loaded {len(RULES_TEXT)} characters of rules.", color=discord.Color.green()))


@bot.command(name="restore")
@commands.guild_only()
@commands.has_permissions(administrator=True)
async def restore_command(ctx):
    if not os.path.isdir(DELETED_DIR):
        await ctx.send(embed=error_embed("No deleted channel backups found."))
        return
    category_files = []
    channel_files = []
    for root, dirs, files in os.walk(DELETED_DIR):
        for fname in files:
            if not fname.endswith(".ztslo"):
                continue
            path = os.path.join(root, fname)
            if fname == CATEGORY_FILE:
                category_files.append(path)
            else:
                channel_files.append(path)
    if not category_files and not channel_files:
        await ctx.send(embed=error_embed("No deleted channel backups found."))
        return
    restored = []
    failed = []
    for path in category_files:
        data = read_ztslo(path) or {}
        name = data.get("NAME") or os.path.basename(os.path.dirname(path)).replace("category-", "")
        existing = discord.utils.get(ctx.guild.categories, name=name)
        if existing:
            restored.append(f"{name} (already exists)")
            try:
                os.remove(path)
            except Exception:
                pass
            continue
        is_public = data.get("IS_PUBLIC", "true") == "true"
        who = (data.get("WHO_CAN_SEE") or "").strip()
        overwrites = {}
        if not is_public:
            ow = discord.PermissionOverwrite()
            ow.view_channel = False
            overwrites[ctx.guild.default_role] = ow
        if who and who != "@everyone":
            for part in who.split(","):
                part = part.strip()
                try:
                    if part.startswith("role:"):
                        role = ctx.guild.get_role(int(part[5:]))
                        if role:
                            ow = discord.PermissionOverwrite()
                            ow.view_channel = True
                            overwrites[role] = ow
                    elif part.startswith("user:"):
                        target_member = ctx.guild.get_member(int(part[5:]))
                        if target_member:
                            ow = discord.PermissionOverwrite()
                            ow.view_channel = True
                            overwrites[target_member] = ow
                except Exception:
                    continue
        try:
            created = await ctx.guild.create_category(name=name, overwrites=overwrites)
            write_category_ztslo(created)
            os.remove(path)
            restored.append(created.name)
        except Exception:
            failed.append(name)
    for path in channel_files:
        data = read_ztslo(path) or {}
        if data.get("IS_THREAD_CHANNEL") == "true":
            failed.append(f"{os.path.basename(path)} (thread, cannot restore)")
            continue
        name = data.get("NAME") or os.path.basename(path)[:-len(".ztslo")]
        is_voice = data.get("IS_VOICE_CHAT") == "true"
        is_announce = data.get("IS_ANNOUCEMENT_CHANNEL") == "true"
        is_public = data.get("IS_PUBLIC", "true") == "true"
        who = (data.get("WHO_CAN_SEE") or "").strip()
        category_name = data.get("CATEGORY_NAME", "")
        category = None
        if category_name:
            category = discord.utils.get(ctx.guild.categories, name=category_name)
        overwrites = {}
        if not is_public:
            ow = discord.PermissionOverwrite()
            ow.view_channel = False
            overwrites[ctx.guild.default_role] = ow
        if who and who != "@everyone":
            for part in who.split(","):
                part = part.strip()
                try:
                    if part.startswith("role:"):
                        role = ctx.guild.get_role(int(part[5:]))
                        if role:
                            ow = discord.PermissionOverwrite()
                            ow.view_channel = True
                            overwrites[role] = ow
                    elif part.startswith("user:"):
                        target_member = ctx.guild.get_member(int(part[5:]))
                        if target_member:
                            ow = discord.PermissionOverwrite()
                            ow.view_channel = True
                            overwrites[target_member] = ow
                except Exception:
                    continue
        try:
            if is_voice:
                created = await ctx.guild.create_voice_channel(name=name, overwrites=overwrites, category=category)
            else:
                ctype = discord.ChannelType.news if is_announce else discord.ChannelType.text
                try:
                    created = await ctx.guild.create_text_channel(name=name, overwrites=overwrites, category=category, type=ctype)
                except Exception:
                    created = await ctx.guild.create_text_channel(name=name, overwrites=overwrites, category=category)
            write_ztslo(created)
            os.remove(path)
            restored.append(created.name)
        except Exception:
            failed.append(name)
    for root, dirs, files in os.walk(DELETED_DIR, topdown=False):
        try:
            if not os.listdir(root):
                os.rmdir(root)
        except Exception:
            pass
    embed = discord.Embed(title="Zeonine Restore", color=discord.Color.green())
    embed.add_field(name="Restored", value=", ".join(restored) if restored else "none", inline=False)
    embed.add_field(name="Failed", value=", ".join(failed) if failed else "none", inline=False)
    await ctx.send(embed=embed)


@bot.command(name="aistatus")
@commands.guild_only()
async def aistatus_command(ctx):
    if AI_PROVIDER == "mistral":
        mode = f"agent {MISTRAL_AGENT_ID}" if MISTRAL_AGENT_ID else "model mistral-large-latest"
        model = mode
    elif AI_PROVIDER == "openai":
        model = OPENAI_MODEL
    elif AI_PROVIDER == "gemini":
        model = GEMINI_MODEL
    else:
        model = ZHIPU_MODEL
    embed = discord.Embed(title="Zeonine AI Status", color=discord.Color.blurple())
    embed.add_field(name="Provider", value=AI_PROVIDER, inline=True)
    embed.add_field(name="Mode", value=model, inline=True)
    embed.add_field(name="Rules loaded", value=f"{len(RULES_TEXT)} chars", inline=True)
    embed.add_field(name="Active daemon bans", value=str(len(HACKBANS)), inline=True)
    await ctx.send(embed=embed)


@bot.command(name="aitest")
@commands.guild_only()
@commands.has_permissions(moderate_members=True)
async def aitest_command(ctx):
    await ctx.send(embed=discord.Embed(title="Zeonine AI Test", description="Testing AI connection...", color=discord.Color.blurple()))
    result = await ai_call("You are a test assistant. Reply with the single word: WORKING", "Say WORKING")
    if result is None:
        await ctx.send(embed=error_embed("AI test failed. AI returned no response."))
        return
    if isinstance(result, str) and result.startswith("ERROR:"):
        await ctx.send(embed=error_embed(f"AI test failed. {result}"))
        return
    await ctx.send(embed=discord.Embed(title="Zeonine AI Test", description=f"AI response: {trim(result, 500)}", color=discord.Color.green()))


@bot.command(name="help")
async def help_command(ctx):
    embed1 = discord.Embed(title="Zeonine - Moderation Commands (1/2)", color=discord.Color.blurple())
    embed1.add_field(name="-ping", value="Checks the bot latency.", inline=False)
    embed1.add_field(name="-osinfo", value="Shows host system info, kernel and Android Build Key if applicable.", inline=False)
    embed1.add_field(name="-mute / -unmute <user> [duration] <reason>", value="Timeouts a member or removes timeout. Duration: s/m/h/d, default 60m.", inline=False)
    embed1.add_field(name="-vmute / -unvmute <user> <reason>", value="Voice mutes or unmutes a member.", inline=False)
    embed1.add_field(name="-deafen / -undeafen <user> <reason>", value="Deafens or undeafens a member in voice.", inline=False)
    embed1.add_field(name="-warn <user> <reason> <number> <duration>", value="Issues warnings that expire after the duration (s/m/h/d).", inline=False)
    embed1.add_field(name="-warns / -clearwarns <user>", value="Lists or removes all active warnings.", inline=False)
    embed1.add_field(name="-kick <user> <reason>", value="Kicks a member.", inline=False)
    embed1.add_field(name="-ban / -unban <user> <reason>", value="Bans or unbans a member.", inline=False)
    embed1.add_field(name="-hackban <user_id> <reason>", value="Preemptively bans a user ID before they join.", inline=False)
    embed1.add_field(name="-dban / -undban <user/id> <reason>", value="Daemon ban: instant ban on rejoin.", inline=False)
    embed1.add_field(name="-banlist", value="Lists all active server bans.", inline=False)
    embed1.add_field(name="-hackbanlist", value="Lists all preemptively hackbanned users.", inline=False)
    embed1.add_field(name="-dbanlist", value="Lists all active daemon bans.", inline=False)
    embed1.add_field(name="-purge <amount> [user]", value="Bulk deletes messages.", inline=False)
    embed1.add_field(name="-nuke", value="Clones the current channel and deletes the old one.", inline=False)
    
    embed2 = discord.Embed(title="Zeonine - Moderation Commands (2/2)", color=discord.Color.blurple())
    embed2.add_field(name="-lockdown / -unlock [channel]", value="Locks or unlocks a channel.", inline=False)
    embed2.add_field(name="-lockall / -unlockall", value="Locks or unlocks all text channels.", inline=False)
    embed2.add_field(name="-softlock / -softunlock [channel]", value="Disables or re-enables attachments and threads.", inline=False)
    embed2.add_field(name="-slowmode <seconds> [channel]", value="Sets slowmode.", inline=False)
    embed2.add_field(name="-addrole / -removerole <user> <role> [reason]", value="Adds or removes a role from a user.", inline=False)
    embed2.add_field(name="-userinfo [user]", value="Shows information about a user.", inline=False)
    embed2.add_field(name="-serverinfo", value="Shows information about the server.", inline=False)
    embed2.add_field(name="-ruleschannel <id> / -reloadrules", value="Sets or reloads the rules channel used by the AI.", inline=False)
    embed2.add_field(name="-restore", value="Restores deleted channels and categories from ztslo backups.", inline=False)
    embed2.add_field(name="-aistatus / -aitest", value="Shows AI status or tests the AI connection.", inline=False)

    await ctx.send(embed=embed1)
    await ctx.send(embed=embed2)


if __name__ == "__main__":
    bot.run(DISCORD_TOKEN)
