"""Slovenski prazniki in delavniki (čiste funkcije)."""
from datetime import date, timedelta

FIXED_HOLIDAYS = {(1, 1), (1, 2), (2, 8), (4, 27), (5, 1), (5, 2),
                  (6, 25), (8, 15), (10, 31), (11, 1), (12, 25), (12, 26)}


def easter_sunday(year):
    """Velika noč (gregorijanski algoritem)."""
    a, b, c = year % 19, year // 100, year % 100
    d, e = b // 4, b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    length = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * length) // 451
    month = (h + length - 7 * m + 114) // 31
    day = (h + length - 7 * m + 114) % 31 + 1
    return date(year, month, day)


def is_holiday(day):
    easter = easter_sunday(day.year)
    return (day.month, day.day) in FIXED_HOLIDAYS or day in {easter, easter + timedelta(days=1),
                                                             easter + timedelta(days=49)}


def is_workday(day):
    return day.weekday() < 5 and not is_holiday(day)
