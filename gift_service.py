import asyncio
import logging
import sqlite3
import os
from datetime import datetime, timedelta

from aiogram import Bot, Dispatcher, types, F
from aiogram.filters import Command, CommandObject
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiocryptopay import AioCryptoPay
from telethon import TelegramClient, errors

# --- КОНФИГУРАЦИЯ ---
API_ID = 20652575
API_HASH = 'c0d5c94ec3c668444dca9525940d876d'
BOT_TOKEN = '8648072212:AAE-hC9VtVpHpAgdY3tgj8GNNEucu1QfRXc'
CRYPTO_PAY_TOKEN = '540011:AARTDw8jiNvxfbJNrCKkEp4l6l50XTuJOYX'
ADMIN_IDS = [7785932103]
STAR_RATE = 0.015  # 1 звезда = 0.015$ (100 звезд = 1.5$)

logging.basicConfig(level=logging.INFO)


# --- СОСТОЯНИЯ ---
class AddAccount(StatesGroup):
    waiting_for_phone = State()
    waiting_for_code = State()
    waiting_for_2fa = State()


class MailingStates(StatesGroup):
    waiting_for_text = State()
    waiting_for_photo = State()
    waiting_for_recipients = State()
    waiting_for_interval = State()


class RentProcess(StatesGroup):
    waiting_for_time = State()


class TopUpStates(StatesGroup):
    waiting_for_sum = State()


# --- БАЗА ДАННЫХ ---
conn = sqlite3.connect('bot_v8.db', check_same_thread=False)
cur = conn.cursor()
cur.execute('CREATE TABLE IF NOT EXISTS users (id INTEGER PRIMARY KEY, balance REAL DEFAULT 0)')
cur.execute('''CREATE TABLE IF NOT EXISTS accounts 
               (phone TEXT PRIMARY KEY, session_path TEXT, price REAL DEFAULT 0.01, 
               rented_by INTEGER DEFAULT NULL, rent_until TEXT DEFAULT NULL)''')
conn.commit()

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher(storage=MemoryStorage())
crypto = AioCryptoPay(token=CRYPTO_PAY_TOKEN)
active_tasks = {}


# --- КЛАВИАТУРЫ ---
def get_main_kb():
    buttons = [
        [types.KeyboardButton(text="💰 Баланс")],
        [types.KeyboardButton(text="📂 Каталог Аккаунтов"), types.KeyboardButton(text="📱 Моя Аренда")],
        [types.KeyboardButton(text="🆘 Support")]
    ]
    return types.ReplyKeyboardMarkup(keyboard=buttons, resize_keyboard=True)


def get_mailing_kb(has_photo=False):
    kb = [
        [types.InlineKeyboardButton(text="📝 Изменить текст", callback_data="set_mail_text")],
        [types.InlineKeyboardButton(text="🖼 Добавить фото", callback_data="set_mail_photo"),
         types.InlineKeyboardButton(text="❌ Удалить фото", callback_data="del_mail_photo")] if has_photo else
        [types.InlineKeyboardButton(text="🖼 Добавить фото", callback_data="set_mail_photo")],
        [types.InlineKeyboardButton(text="👥 Получатели", callback_data="set_mail_targets"),
         types.InlineKeyboardButton(text="⏱ Интервал", callback_data="set_mail_delay")],
        [types.InlineKeyboardButton(text="🔄 ЗАПУСТИТЬ РАССЫЛКУ", callback_data="start_mailing_final")],
        [types.InlineKeyboardButton(text="🚫 Прекратить аренду", callback_data="cancel_rent_confirm")],
        [types.InlineKeyboardButton(text="⬅️ Назад", callback_data="back_to_my_rents")]
    ]
    return types.InlineKeyboardMarkup(inline_keyboard=kb)


# --- РАССЫЛКА ---
async def cyclic_mailing_task(user_id, phone, targets, text, photo, delay):
    while True:
        cur.execute("SELECT rented_by, rent_until FROM accounts WHERE phone=?", (phone,))
        row = cur.fetchone()
        if not row or row[0] != user_id or row[1] <= datetime.now().isoformat(): break

        client = TelegramClient(f"sessions/{phone}", API_ID, API_HASH)
        try:
            await client.connect()
            for target in targets:
                try:
                    entity = await client.get_entity(target)
                    if photo and os.path.exists(photo):
                        await client.send_file(entity, photo, caption=text)
                    else:
                        await client.send_message(entity, text)
                except:
                    pass
                await asyncio.sleep(delay)
            await client.disconnect()
        except:
            break
        await asyncio.sleep(20)


# --- ОБРАБОТЧИКИ ---

@dp.message(Command("start"))
async def cmd_start(message: types.Message, state: FSMContext):
    await state.clear()
    cur.execute("INSERT OR IGNORE INTO users (id, balance) VALUES (?, ?)", (message.from_user.id, 0.0))
    conn.commit()
    await message.answer_photo(
        photo="https://i.postimg.cc/7Z9Zz9z9/welcome.jpg",  # Пример фото для старта
        caption="👋 Приветствуем в сервисе!\n\nИспользуйте меню для навигации.",
        reply_markup=get_main_kb()
    )


@dp.message(F.text == "🆘 Support")
async def support_cmd(message: types.Message):
    kb = types.InlineKeyboardMarkup(inline_keyboard=[
        [types.InlineKeyboardButton(text="Написать в поддержку", url="https://t.me/Dutsi18")]
    ])
    await message.answer("По всем вопросам обращайтесь к нашему менеджеру:", reply_markup=kb)


# --- БАЛАНС И STARS ---
@dp.message(F.text == "💰 Баланс")
async def balance_view(message: types.Message):
    cur.execute("SELECT balance FROM users WHERE id=?", (message.from_user.id,))
    res = cur.fetchone()
    kb = types.InlineKeyboardMarkup(inline_keyboard=[
        [types.InlineKeyboardButton(text="USDT (CryptoPay)", callback_data="pay_crypto_start")],
        [types.InlineKeyboardButton(text="Telegram Stars ⭐", callback_data="pay_stars_start")]
    ])
    await message.answer_photo(
        photo="https://i.postimg.cc/brvP0vS6/wallet.jpg",
        caption=f"💳 Ваш баланс: **${res[0]:.2f}**\n\nВыберите способ пополнения:",
        reply_markup=kb,
        parse_mode="Markdown"
    )


@dp.callback_query(F.data == "pay_stars_start")
async def pay_stars(call: types.CallbackQuery):
    # Генерация инвойса на 100 звезд
    stars_amount = 100
    prices = [types.LabeledPrice(label="Пополнение баланса", amount=stars_amount)]
    await call.message.answer_invoice(
        title="Пополнение баланса (100 Stars)",
        description=f"Зачисление ${stars_amount * STAR_RATE} на ваш баланс",
        prices=prices,
        payload="stars_topup",
        currency="XTR"
    )


@dp.pre_checkout_query()
async def pre_checkout(query: types.PreCheckoutQuery):
    await query.answer(ok=True)


@dp.message(F.successful_payment)
async def success_pay(message: types.Message):
    amount_usd = message.successful_payment.total_amount * STAR_RATE
    cur.execute("UPDATE users SET balance = balance + ? WHERE id = ?", (amount_usd, message.from_user.id))
    conn.commit()
    await message.answer(f"✅ Оплата прошла! Начислено ${amount_usd:.2f}")


# --- КАТАЛОГ ---
@dp.message(F.text == "📂 Каталог Аккаунтов")
async def catalog(message: types.Message):
    cur.execute("SELECT phone, price FROM accounts WHERE rented_by IS NULL")
    rows = cur.fetchall()
    if not rows: return await message.answer("Аккаунтов нет в наличии.")
    kb = types.InlineKeyboardMarkup(inline_keyboard=[
        [types.InlineKeyboardButton(text=f"📱 {p} (${pr}/мин)", callback_data=f"rent_init_{p}")] for p, pr in rows
    ])
    await message.answer_photo(
        photo="https://i.postimg.cc/kG8XzS9p/catalog.jpg",
        caption="Выберите аккаунт для аренды:",
        reply_markup=kb
    )


# --- МОЯ АРЕНДА И РЕДАКЦИЯ ---
@dp.message(F.text == "📱 Моя Аренда")
async def my_rents(message: types.Message):
    cur.execute("SELECT phone FROM accounts WHERE rented_by = ?", (message.from_user.id,))
    rows = cur.fetchall()
    if not rows: return await message.answer("У вас нет активной аренды.")
    kb = types.InlineKeyboardMarkup(inline_keyboard=[
        [types.InlineKeyboardButton(text=f"⚙️ {p[0]}", callback_data=f"setup_mail_{p[0]}")] for p in rows
    ])
    await message.answer_photo(
        photo="https://i.postimg.cc/0jYfG6mB/rent.jpg",
        caption="Ваши активные сессии:",
        reply_markup=kb
    )


@dp.callback_query(F.data.startswith("setup_mail_"))
async def setup_mail(call: types.CallbackQuery, state: FSMContext):
    phone = call.data.replace("setup_mail_", "")
    data = await state.get_data()
    await state.update_data(m_phone=phone)
    await call.message.answer(
        f"🛠 Редактирование рассылки для: `{phone}`",
        reply_markup=get_mailing_kb(has_photo=bool(data.get('m_photo')))
    )


@dp.callback_query(F.data == "set_mail_photo")
async def mail_photo_step(call: types.CallbackQuery, state: FSMContext):
    await call.message.answer("Отправьте изображение для рассылки:")
    await state.set_state(MailingStates.waiting_for_photo)


@dp.message(MailingStates.waiting_for_photo, F.photo)
async def mail_photo_save(message: types.Message, state: FSMContext):
    if not os.path.exists("temp_photos"): os.makedirs("temp_photos")
    path = f"temp_photos/{message.from_user.id}.jpg"
    await bot.download_file((await bot.get_file(message.photo[-1].file_id)).file_path, path)
    await state.update_data(m_photo=path)
    await message.answer("✅ Фотография сохранена для рассылки!", reply_markup=get_main_kb())


@dp.callback_query(F.data == "set_mail_delay")
async def mail_delay_step(call: types.CallbackQuery, state: FSMContext):
    await call.message.answer("Введите интервал между сообщениями (в секундах):")
    await state.set_state(MailingStates.waiting_for_interval)


@dp.message(MailingStates.waiting_for_interval)
async def mail_delay_save(message: types.Message, state: FSMContext):
    if message.text.isdigit():
        await state.update_data(m_delay=int(message.text))
        await message.answer(f"✅ Интервал {message.text} сек. установлен.")
    else:
        await message.answer("Введите число!")


# --- СТАНДАРТНЫЕ ФУНКЦИИ (АРЕНДА, CRYPTO) ---
@dp.callback_query(F.data == "pay_crypto_start")
async def crypto_init(call: types.CallbackQuery, state: FSMContext):
    await call.message.answer("Введите сумму в $:");
    await state.set_state(TopUpStates.waiting_for_sum)


@dp.message(TopUpStates.waiting_for_sum)
async def crypto_invoice(message: types.Message, state: FSMContext):
    try:
        amt = float(message.text.replace(',', '.'))
        inv = await crypto.create_invoice(asset='USDT', amount=amt)
        kb = types.InlineKeyboardMarkup(
            inline_keyboard=[[types.InlineKeyboardButton(text="Оплатить", url=inv.bot_invoice_url)],
                             [types.InlineKeyboardButton(text="Проверить ✅",
                                                         callback_data=f"chk_{inv.invoice_id}_{amt}")]])
        await message.answer(f"Счет на ${amt}:", reply_markup=kb);
        await state.clear()
    except:
        await message.answer("Ошибка в сумме.")


@dp.callback_query(F.data.startswith("chk_"))
async def chk_pay(call: types.CallbackQuery):
    _, iid, amt = call.data.split('_')
    inv = await crypto.get_invoices(invoice_ids=int(iid))
    if inv and inv.status == 'paid':
        cur.execute("UPDATE users SET balance = balance + ? WHERE id = ?", (float(amt), call.from_user.id))
        conn.commit();
        await call.message.edit_text("✅ Баланс пополнен!")
    else:
        await call.answer("Не оплачено", show_alert=True)


@dp.callback_query(F.data.startswith("rent_init_"))
async def rent_1(call: types.CallbackQuery, state: FSMContext):
    await state.update_data(rent_phone=call.data.replace("rent_init_", ""))
    await call.message.answer("Время аренды (мин):");
    await state.set_state(RentProcess.waiting_for_time)


@dp.message(RentProcess.waiting_for_time)
async def rent_2(message: types.Message, state: FSMContext):
    if not message.text.isdigit(): return
    mins = int(message.text);
    data = await state.get_data();
    phone = data['rent_phone']
    cur.execute("SELECT price FROM accounts WHERE phone=?", (phone,))
    price = cur.fetchone()[0] * mins
    cur.execute("SELECT balance FROM users WHERE id=?", (message.from_user.id,))
    if cur.fetchone()[0] < price: return await message.answer("Недостаточно средств.")
    until = (datetime.now() + timedelta(minutes=mins)).isoformat()
    cur.execute("UPDATE users SET balance = balance - ? WHERE id = ?", (price, message.from_user.id))
    cur.execute("UPDATE accounts SET rented_by = ?, rent_until = ? WHERE phone = ?",
                (message.from_user.id, until, phone))
    conn.commit();
    await message.answer("✅ Аренда активна!", reply_markup=get_main_kb());
    await state.clear()


@dp.callback_query(F.data == "start_mailing_final")
async def start_mail(call: types.CallbackQuery, state: FSMContext):
    data = await state.get_data()
    if not data.get('m_text') or not data.get('m_targets'):
        return await call.answer("Заполните текст и цели!", show_alert=True)
    phone = data['m_phone']
    if phone in active_tasks: active_tasks[phone].cancel()
    active_tasks[phone] = asyncio.create_task(
        cyclic_mailing_task(call.from_user.id, phone, data['m_targets'], data['m_text'], data.get('m_photo'),
                            data.get('m_delay', 10)))
    await call.message.answer("🚀 Рассылка запущена!")


@dp.callback_query(F.data == "set_mail_targets")
async def target_set(call: types.CallbackQuery, state: FSMContext):
    await call.message.answer("Введите цели (через запятую):");
    await state.set_state(MailingStates.waiting_for_recipients)


@dp.message(MailingStates.waiting_for_recipients)
async def target_save(message: types.Message, state: FSMContext):
    targets = [t.strip() for t in message.text.replace('\n', ',').split(',') if t.strip()]
    await state.update_data(m_targets=targets);
    await message.answer(f"✅ Целей: {len(targets)}")


@dp.callback_query(F.data == "set_mail_text")
async def text_set(call: types.CallbackQuery, state: FSMContext):
    await call.message.answer("Введите текст:");
    await state.set_state(MailingStates.waiting_for_text)


@dp.message(MailingStates.waiting_for_text)
async def text_save(message: types.Message, state: FSMContext):
    await state.update_data(m_text=message.text);
    await message.answer("✅ Текст сохранен.")


@dp.callback_query(F.data == "cancel_rent_confirm")
async def stop_rent(call: types.CallbackQuery, state: FSMContext):
    data = await state.get_data();
    phone = data.get('m_phone')
    if phone in active_tasks: active_tasks[phone].cancel()
    cur.execute("UPDATE accounts SET rented_by=NULL, rent_until=NULL WHERE phone=?", (phone,))
    conn.commit();
    await call.message.answer("🚫 Аренда завершена.");
    await state.clear()


async def main():
    if not os.path.exists("sessions"): os.makedirs("sessions")
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())