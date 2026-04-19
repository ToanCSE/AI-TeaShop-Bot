import os
import re
import csv
import uuid
import asyncio
from datetime import datetime
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import Application, MessageHandler, CallbackQueryHandler, filters, ContextTypes
from openai import AsyncOpenAI

TELEGRAM_TOKEN = "YOUR_API_KEY_HERE"
GEMINI_API_KEY = "YOUR_API_KEY_HERE"
ADMIN_CHAT_ID = "YOUR_API_KEY_HERE"

client = AsyncOpenAI(api_key=GEMINI_API_KEY, base_url="https://generativelanguage.googleapis.com/v1beta/openai/")

DYNAMIC_MENU = ""
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
chat_storage = {}
order_mapping = {} 

# ==========================================
# ĐỌC FILE MENU (CSV)
# ==========================================
def load_menu():
    global DYNAMIC_MENU
    file_path = os.path.join(BASE_DIR, "Menu.csv")
    encodings = ['utf-8-sig', 'utf-8', 'cp1258']
    for enc in encodings:
        try:
            with open(file_path, mode='r', encoding=enc) as f:
                reader = csv.DictReader(f, delimiter=';')
                categories = {}
                for row in reader:
                    if str(row.get('available', '')).strip().upper() == 'TRUE':
                        cat = row.get('category', 'Khác')
                        name = row.get('name', 'Món')
                        pm, pl = row.get('price_m', '0'), row.get('price_l', '0')
                        if cat not in categories: categories[cat] = []
                        categories[cat].append(f"{name} (M:{int(pm)//1000}k/L:{int(pl)//1000}k)")
                text = ""
                for cat, items in categories.items():
                    text += f"- {cat}: {', '.join(items)}\n"
                DYNAMIC_MENU = text
                return
        except: continue

# ==========================================
# GHI FILE ĐƠN HÀNG - Dùng để tổng hợp đơn về 1 chỗ để dễ kiểm soát
# ==========================================
def save_order(order_id, user_name, phone, details, total_price):
    file_path = os.path.join(BASE_DIR, "don_hang.csv")
    file_exists = os.path.isfile(file_path)
    with open(file_path, mode='a', newline='', encoding='utf-8-sig') as f:
        writer = csv.writer(f)
        if not file_exists:
            writer.writerow(['ID', 'Thời gian', 'Khách hàng', 'SĐT', 'Chi tiết đơn', 'Tổng tiền'])
        writer.writerow([order_id, datetime.now().strftime("%H:%M"), user_name, phone, details, f"{total_price}đ"])

# ==========================================
# XỬ LÝ CHAT
# ==========================================
async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not update.message or not update.message.text: return
    
    user_id = update.message.from_user.id
    user_name = update.message.from_user.full_name
    user_input = update.message.text

    if user_id not in chat_storage: chat_storage[user_id] = []

    system_prompt = f"""
    Bạn là cô chủ quán trà sữa. Xưng 'cô', gọi khách là 'con'.
    Menu: {DYNAMIC_MENU}
    
    LUẬT:
    1. Hỗ trợ khách chọn món và xin Số Điện Thoại.
    2. Hỏi khách muốn trả TIỀN MẶT hay CHUYỂN KHOẢN.
    3. Khi đã có đủ (Món + SĐT + Phương thức), chốt đơn bằng mã cuối: 
       [DONE_ORDER]|<danh sách món>|<SĐT>|<tiền số>|<loại: CASH hoặc BANK>
    4. Nhắc khách hotline: 0123456789.
    """
    
    messages = [{"role": "system", "content": system_prompt}]
    messages.extend(chat_storage[user_id][-5:]) 
    messages.append({"role": "user", "content": user_input})
    
    try:
        res = await client.chat.completions.create(model="gemini-2.5-flash", messages=messages)
        reply = res.choices[0].message.content
        chat_storage[user_id].append({"role": "user", "content": user_input})
        chat_storage[user_id].append({"role": "assistant", "content": reply})

        if "[DONE_ORDER]" in reply:
            clean_reply = reply.split("[DONE_ORDER]")[0].strip()
            await update.message.reply_text(clean_reply)
            
            parts = reply.split("|")
            details, phone, amount, p_type = parts[1], parts[2], parts[3], parts[4].strip()
            oid = str(uuid.uuid4())[:6].upper()
            
            # Lưu đơn vào file
            save_order(oid, user_name, phone, details, amount)
            order_mapping[oid] = user_id 

            # Nếu là chuyển khoản -> Gửi mã QR
            if "BANK" in p_type.upper():
                ngan_hang = "tpb"
                stk = "0772037316"
                
                qr_url = f"https://img.vietqr.io/image/{ngan_hang}-{stk}-compact2.png?amount={amount}&addInfo=TraSua_{oid}"
                
                await update.message.reply_photo(qr_url, caption=f"Đây là mã QR đơn #{oid} của con nhe!")
            
            await update.message.reply_text(f"✅ Cô đã nhận đơn #{oid}. Con đợi xíu cô làm xong cô gọi nhe!")
            
            # Gửi về cho Admin kèm 2 nút bấm
            keyboard = [
                [InlineKeyboardButton("✅ Hoàn thành", callback_data=f"done_{oid}"),
                 InlineKeyboardButton("❌ Hủy đơn", callback_data=f"cancel_{oid}")]
            ]
            admin_msg = f"🔔 ĐƠN MỚI #{oid}\n👤 Khách: {user_name}\n📞 SĐT: {phone}\n🥤 Món: {details}\n💰 Tổng: {amount}đ\n💳 Loại: {p_type}"
            await context.bot.send_message(ADMIN_CHAT_ID, admin_msg, reply_markup=InlineKeyboardMarkup(keyboard))
            
            chat_storage[user_id] = []
        else:
            await update.message.reply_text(reply)
    except Exception as e: print(f"Lỗi: {e}")

# ==========================================
# ADMIN - Dùng để thao tác khi đã hoàn thành đơn
# ==========================================
async def button_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    
    data = query.data.split("_")
    action, oid = data[0], data[1]
    
    if oid in order_mapping:
        user_id = order_mapping[oid]
        if action == "done":
            await context.bot.send_message(user_id, f"🥤 Món của con ở đơn #{oid} đã xong rồi nhe! Mời con ra nhận nước nhen.")
            await query.edit_message_text(text=f"{query.message.text}\n\n✅ TRẠNG THÁI: ĐÃ XONG")
        elif action == "cancel":
            await context.bot.send_message(user_id, f"📩 Cô rất tiếc! Đơn #{oid} của con bị hủy rồi (có thể do hết món). Con thông cảm cho cô nhe!. Hotline: 0123456789")
            await query.edit_message_text(text=f"{query.message.text}\n\n❌ TRẠNG THÁI: ĐÃ HỦY")
    else:
        await query.edit_message_text(text="⚠️ Đơn này đã cũ hoặc Bot đã khởi động lại, không thể gửi tin nhắn cho khách.")

# ==========================================
# RUN
# ==========================================
def main():
    load_menu()
    app = Application.builder().token(TELEGRAM_TOKEN).build()
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message))
    app.add_handler(CallbackQueryHandler(button_handler))
    print("Hệ thống đã sẵn sàng!")
    app.run_polling(drop_pending_updates=True)

if __name__ == '__main__':
    main()