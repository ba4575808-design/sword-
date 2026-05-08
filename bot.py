import os
import sys
import re
import time
import logging
import tempfile
import subprocess
import textwrap

import telebot
import cv2
import numpy as np
import arabic_reshaper
import yt_dlp
from bidi.algorithm import get_display
from PIL import Image, ImageDraw, ImageFont
from telebot.types import InlineKeyboardMarkup, InlineKeyboardButton

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    stream=sys.stdout,
)
logger = logging.getLogger(__name__)

BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN")
if not BOT_TOKEN:
    logger.error("TELEGRAM_BOT_TOKEN is not set. Exiting.")
    sys.exit(1)

bot = telebot.TeleBot(BOT_TOKEN)

BOT_NAME = "『↵أﭑجـــــ᭄ــــر۽م𓆩 𝓐𝓖𝓡𝓐"
BOT_DESCRIPTION = (
    "『↵أﭑجـــــ᭄ــــر۽م𓆩 𝓐𝓖𝓡𝓐\n\n"
    "بوت تحميل الفيديوهات من جميع المواقع\n"
    "يوتيوب | تيك توك | إنستغرام | تويتر | فيسبوك وأكثر\n\n"
    "أرسل رابط أي فيديو وسأحمّله لك فوراً!\n\n"
    "للتواصل مع الصانع: @TJV99"
)
BOT_SHORT_DESCRIPTION = "『↵أﭑجـــــ᭄ــــر۽م𓆩 𝓐𝓖𝓡𝓐 | تحميل الفيديوهات | @TJV99"

REQUIRED_CHANNELS = [
    {"username": "wodkvkds",    "label": "📢 القناة الأولى"},
    {"username": "fhkthdujd",   "label": "📢 القناة الثانية"},
    {"username": "svwjukqvjke", "label": "📢 القناة الثالثة"},
    {"username": "jfkekdkc",    "label": "📢 القناة الرابعة"},
    {"username": "ssbodr",      "label": "📢 القناة الخامسة"},
]

URL_REGEX = re.compile(r"https?://[^\s]+")

SUPPORTED_SITES = (
    "يوتيوب • تيك توك • إنستغرام • تويتر/X • فيسبوك • "
    "ساوند كلاود • تويتش • ديلي موشن • ريديت • بنتيريست "
    "وأكثر من 1000 موقع آخر"
)

WELCOME_TEXT = (
    f"*{BOT_NAME}*\n\n"
    "أهلاً وسهلاً! 🎬\n\n"
    "أرسل رابط الفيديو من أي موقع وسأحمّله لك مباشرةً.\n\n"
    f"📌 *المواقع المدعومة:*\n{SUPPORTED_SITES}\n\n"
    "💡 يمكنك أيضاً إرسال فيديو مع النص العربي لإضافة تأثير الظلام والنص عليه.\n\n"
    "👤 *تواصل مع الصانع:* @TJV99"
)

user_data = {}

FONT_PATHS = [
    "/nix/var/nix/profiles/default/share/fonts/truetype/DejaVuSans.ttf",
    "/run/current-system/sw/share/fonts/truetype/DejaVuSans.ttf",
]


def find_font(size=52):
    for path in FONT_PATHS:
        if os.path.exists(path):
            try:
                return ImageFont.truetype(path, size)
            except Exception:
                continue
    import glob
    matches = glob.glob("/nix/store/*/share/fonts/**/*.ttf", recursive=True)
    for m in matches:
        try:
            return ImageFont.truetype(m, size)
        except Exception:
            continue
    return ImageFont.load_default()


def reshape_arabic(text):
    reshaped = arabic_reshaper.reshape(text)
    return get_display(reshaped)


def set_bot_info():
    try:
        bot.set_my_name(BOT_NAME)
        bot.set_my_description(BOT_DESCRIPTION)
        bot.set_my_short_description(BOT_SHORT_DESCRIPTION)
        logger.info("Bot name and description set successfully.")
    except Exception as e:
        logger.warning("Could not set bot info: %s", e)


def is_subscribed(user_id, channel):
    try:
        member = bot.get_chat_member(f"@{channel}", user_id)
        return member.status in ("member", "administrator", "creator")
    except Exception as e:
        logger.warning("Could not check membership for @%s: %s", channel, e)
        return False


def get_unsubscribed_channels(user_id):
    return [ch for ch in REQUIRED_CHANNELS if not is_subscribed(user_id, ch["username"])]


def subscription_keyboard(unsubscribed):
    markup = InlineKeyboardMarkup(row_width=1)
    for ch in unsubscribed:
        markup.add(InlineKeyboardButton(text=ch["label"], url=f"https://t.me/{ch['username']}"))
    markup.add(InlineKeyboardButton(text="✅ اشتركت، تحقق الآن", callback_data="check_subscription"))
    return markup


def send_subscription_required(chat_id, user_id):
    unsubscribed = get_unsubscribed_channels(user_id)
    if not unsubscribed:
        return
    bot.send_message(
        chat_id,
        "⛔️ *يجب الاشتراك في جميع القنوات لاستخدام البوت!*\n\n"
        "اشترك في القنوات التالية ثم اضغط على زر التحقق:",
        parse_mode="Markdown",
        reply_markup=subscription_keyboard(unsubscribed),
    )


def require_subscription(func):
    def wrapper(message, *args, **kwargs):
        uid = message.from_user.id
        unsubscribed = get_unsubscribed_channels(uid)
        if unsubscribed:
            send_subscription_required(message.chat.id, uid)
            return
        return func(message, *args, **kwargs)
    return wrapper


def download_video(url, output_dir):
    output_template = os.path.join(output_dir, "video.%(ext)s")
    ydl_opts = {
        "outtmpl": output_template,
        "format": "bestvideo[ext=mp4][filesize<48M]+bestaudio[ext=m4a]/best[ext=mp4][filesize<48M]/best[filesize<48M]/best",
        "merge_output_format": "mp4",
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "max_filesize": 50 * 1024 * 1024,
    }
    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        info = ydl.extract_info(url, download=True)
        title = info.get("title", "video")
    for fname in os.listdir(output_dir):
        if fname.startswith("video."):
            return os.path.join(output_dir, fname), title
    raise RuntimeError("Downloaded file not found.")


def add_overlay_and_text(input_path, text, output_path):
    cap = cv2.VideoCapture(input_path)
    if not cap.isOpened():
        raise RuntimeError("Cannot open video file")
    fps = cap.get(cv2.CAP_PROP_FPS) or 25
    width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    temp_output = output_path + ".raw.mp4"
    fourcc = cv2.VideoWriter_fourcc(*"mp4v")
    out = cv2.VideoWriter(temp_output, fourcc, fps, (width, height))
    font_size = max(30, width // 18)
    font = find_font(font_size)
    display_text = reshape_arabic(text)
    max_chars = max(1, width // (font_size // 2 + 4))
    lines = textwrap.wrap(display_text, width=max_chars) or [display_text]
    line_height = font_size + 12
    banner_height = line_height * len(lines) + 24
    text_banner_bgr = np.zeros((banner_height, width, 3), dtype=np.uint8)
    pil_banner = Image.fromarray(cv2.cvtColor(text_banner_bgr, cv2.COLOR_BGR2RGB))
    draw = ImageDraw.Draw(pil_banner)
    for i, line in enumerate(lines):
        y = 12 + i * line_height
        bbox = draw.textbbox((0, 0), line, font=font)
        text_w = bbox[2] - bbox[0]
        x = max(0, (width - text_w) // 2)
        draw.text((x + 2, y + 2), line, font=font, fill=(0, 0, 0, 200))
        draw.text((x, y), line, font=font, fill=(255, 255, 255, 255))
    text_banner_bgr = cv2.cvtColor(np.array(pil_banner), cv2.COLOR_RGB2BGR)
    while True:
        ret, frame = cap.read()
        if not ret:
            break
        frame = (frame.astype(np.float32) * 0.60).astype(np.uint8)
        bh = min(banner_height, height)
        roi = frame[0:bh, 0:width]
        banner_roi = text_banner_bgr[0:bh, 0:width]
        frame[0:bh, 0:width] = cv2.addWeighted(roi, 0.5, banner_roi, 1.0, 0)
        out.write(frame)
    cap.release()
    out.release()
    subprocess.run(
        ["ffmpeg", "-y", "-i", temp_output, "-c:v", "libx264", "-preset", "fast",
         "-crf", "23", "-pix_fmt", "yuv420p", "-movflags", "+faststart", "-an", output_path],
        check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    os.remove(temp_output)


def reencode_for_telegram(input_path, output_path):
    subprocess.run(
        ["ffmpeg", "-y", "-i", input_path, "-c:v", "libx264", "-preset", "fast",
         "-crf", "23", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "128k",
         "-movflags", "+faststart", output_path],
        check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )


@bot.message_handler(commands=["start", "help"])
def cmd_start(message):
    uid = message.from_user.id
    unsubscribed = get_unsubscribed_channels(uid)
    if unsubscribed:
        send_subscription_required(message.chat.id, uid)
        return
    bot.send_message(message.chat.id, WELCOME_TEXT, parse_mode="Markdown")


@bot.callback_query_handler(func=lambda call: call.data == "check_subscription")
def handle_check_subscription(call):
    uid = call.from_user.id
    unsubscribed = get_unsubscribed_channels(uid)
    if unsubscribed:
        try:
            bot.edit_message_reply_markup(
                chat_id=call.message.chat.id,
                message_id=call.message.message_id,
                reply_markup=subscription_keyboard(unsubscribed),
            )
        except Exception:
            pass
        bot.answer_callback_query(call.id, "⛔️ لم تشترك في جميع القنوات بعد!", show_alert=True)
    else:
        try:
            bot.delete_message(call.message.chat.id, call.message.message_id)
        except Exception:
            pass
        bot.answer_callback_query(call.id, "✅ تم التحقق! يمكنك الآن استخدام البوت.")
        bot.send_message(call.message.chat.id, WELCOME_TEXT, parse_mode="Markdown")


@bot.message_handler(content_types=["video", "document"])
@require_subscription
def handle_video_upload(message):
    uid = message.from_user.id
    if message.content_type == "video":
        file_id = message.video.file_id
    else:
        mime = message.document.mime_type or ""
        if "video" not in mime:
            bot.send_message(message.chat.id, "الرجاء إرسال ملف فيديو.")
            return
        file_id = message.document.file_id
    user_data[uid] = {"file_id": file_id, "mode": "overlay"}
    bot.send_message(message.chat.id, "✅ تم استلام الفيديو!\nأرسل الآن النص العربي.")


@bot.message_handler(content_types=["text"])
@require_subscription
def handle_text(message):
    uid = message.from_user.id
    text = message.text.strip()
    if text.startswith("/"):
        return
    url_match = URL_REGEX.search(text)
    if url_match:
        handle_url_download(message, url_match.group(0))
        return
    if uid in user_data and user_data[uid].get("mode") == "overlay":
        handle_overlay_text(message, text)
        return
    bot.send_message(message.chat.id, "📎 أرسل رابط فيديو لتحميله، أو أرسل فيديو لإضافة نص عليه.")


def handle_url_download(message, url):
    waiting = bot.send_message(message.chat.id, "⏳ جاري تحميل الفيديو... يرجى الانتظار.")
    try:
        with tempfile.TemporaryDirectory() as tmpdir:
            result = download_video(url, tmpdir)
            video_path, title = result if isinstance(result, tuple) else (result, "video")
            reencoded = os.path.join(tmpdir, "final.mp4")
            reencode_for_telegram(video_path, reencoded)
            if os.path.getsize(reencoded) > 50 * 1024 * 1024:
                bot.send_message(message.chat.id, "⚠️ حجم الفيديو كبير جداً، لا يمكن إرساله.")
                return
            with open(reencoded, "rb") as f:
                bot.send_video(
                    message.chat.id, f,
                    caption=f"『↵أﭑجـــــ᭄ــــر۽م𓆩 𝓐𝓖𝓡𝓐\n\n🎬 {title}\n\n👤 تواصل مع الصانع: @TJV99",
                    supports_streaming=True,
                )
    except yt_dlp.utils.DownloadError:
        bot.send_message(message.chat.id, "❌ تعذّر تحميل الفيديو. تأكد من أن الرابط صحيح.")
    except Exception as e:
        bot.send_message(message.chat.id, f"❌ حدث خطأ: {e}")
    finally:
        try:
            bot.delete_message(message.chat.id, waiting.message_id)
        except Exception:
            pass


def handle_overlay_text(message, text):
    uid = message.from_user.id
    file_id = user_data[uid]["file_id"]
    waiting = bot.send_message(message.chat.id, "⏳ جاري المعالجة... يرجى الانتظار.")
    try:
        file_info = bot.get_file(file_id)
        downloaded = bot.download_file(file_info.file_path)
        with tempfile.TemporaryDirectory() as tmpdir:
            input_path = os.path.join(tmpdir, "input.mp4")
            output_path = os.path.join(tmpdir, "output.mp4")
            with open(input_path, "wb") as f:
                f.write(downloaded)
            add_overlay_and_text(input_path, text, output_path)
            with open(output_path, "rb") as f:
                bot.send_video(
                    message.chat.id, f,
                    caption=f"『↵أﭑجـــــ᭄ــــر۽م𓆩 𝓐𝓖𝓡𝓐\n\n✅ {text}\n\n👤 تواصل مع الصانع: @TJV99",
                    supports_streaming=True,
                )
    except Exception as e:
        bot.send_message(message.chat.id, f"❌ حدث خطأ: {e}")
    finally:
        try:
            bot.delete_message(message.chat.id, waiting.message_id)
        except Exception:
            pass
        user_data.pop(uid, None)


def run_bot():
    logger.info("Bot is starting...")
    set_bot_info()
    retry_delay = 5
    max_delay = 60
    while True:
        try:
            logger.info("Polling for messages...")
            bot.infinity_polling(timeout=30, long_polling_timeout=20)
        except Exception as e:
            logger.error("Polling crashed: %s — restarting in %ss", e, retry_delay)
            time.sleep(retry_delay)
            retry_delay = min(retry_delay * 2, max_delay)
        else:
            retry_delay = 5


if __name__ == "__main__":
    run_bot()
