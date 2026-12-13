"""Скрипт сервиса ya. Шаблон создан автоматически — впишите свою логику в run()."""

NAME = 'ya'
DESCRIPTION = "Шаблон: выводит полученные номера и ждёт SMS на них"


def run(numbers, console, session):
    """numbers — номера заказа (строки), console — rich Console, session — заказ и SMS.

    session.sms()                  {номер: [Sms, ...]} — что пришло к этому моменту
    session.watch()                генератор: каждое новое SMS, пока не придёт на все номера
    session.wait_sms(phone, 120)   первое SMS на номер или None, если не дождались
    session.seconds_left           сколько секунд ещё живут номера
    session.order_id / .service / .country / .operator — параметры заказа
    У Sms есть поля phone, text и code (код из SMS, если сервис его выделил).
    """
    console.print(f"Получено номеров: {len(numbers)}")
    for phone in numbers:
        console.print(phone, markup=False)

    console.print("Жду SMS, Ctrl+C — остановить.", markup=False)
    with console.status("Жду SMS…"):
        for sms in session.watch():
            console.print(f"{sms.phone}: {sms.code or sms.text}", markup=False)
    console.print("Ожидание SMS закончено.", markup=False)
