"""Маскирование персональных данных ДО отправки текста во внешний API."""
import re

_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
# Карта с разделителями: 4-4-4-4 (до 19 цифр) или 4-6-5 (Amex). Группы по 5 цифр
# (номера заказов через пробел) под этот шаблон не подходят.
_CARD_GROUPED = re.compile(
    r"(?<!\d)(?:\d{4}([ -])\d{4}\1\d{4}\1\d{4}(?:\1\d{1,3})?|\d{4}([ -])\d{6}\2\d{5})(?!\d)"
)
# Карта слитно: 13-19 цифр, маскируем только если проходит проверку Луна,
# чтобы не съесть длинные номера заказов и трек-номера.
_CARD_PLAIN = re.compile(r"(?<!\d)\d{13,19}(?!\d)")
_PHONE = re.compile(r"(?<!\d)(?:\+7|8)[\s(-]*\d{3}[\s)-]*\d{3}[\s-]*\d{2}[\s-]*\d{2}(?!\d)")


def _luhn(digits: str) -> bool:
    total = 0
    for i, ch in enumerate(reversed(digits)):
        n = int(ch)
        if i % 2:
            n *= 2
            if n > 9:
                n -= 9
        total += n
    return total % 10 == 0


def redact(text: str) -> str:
    text = _EMAIL.sub("[EMAIL]", text)
    text = _CARD_GROUPED.sub("[CARD]", text)
    text = _CARD_PLAIN.sub(lambda m: "[CARD]" if _luhn(m.group()) else m.group(), text)
    return _PHONE.sub("[PHONE]", text)  # после карт: границы по цифрам не дают задеть длинные числа
