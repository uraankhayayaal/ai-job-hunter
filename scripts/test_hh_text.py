#!/usr/bin/env python3
"""Тесты hh_text.parse_details: старый/новый макеты, отсутствующая строка
зрителей, многосекционные страницы, виджет «Преимущества работы в X»."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from hh_text import parse_details

FAILS = []


def check(name, actual, expected):
    if actual != expected:
        FAILS.append("%s: ожидалось %r, получено %r" % (name, expected, actual))


BSK = [
    "Вакансия AI-native разработчик (senior) в Москве, работа в компании БКС IT & Digital",
    "Ищу работу", "Войти", "Создать резюме",
    "AI-native разработчик (senior)",
    "Уровень дохода не указан",
    "Опыт работы: более 6 лет",
    "Тип занятостиПолная занятость",
    "Оформление:",
    "Трудовой договор",
    "График: 5/2",
    "Рабочие часы: 8",
    "Формат работы: удалённо",
    "Сейчас эту вакансию смотрят 111 человек",
    "Откликнуться",
    "БКС IT & Digital",
    "Напишите телефон, чтобы работодатель мог связаться с вами",
    "Чем предстоит заниматься:",
    "Задача одна;",
    "Задача две.",
    "Наши ожидания:",
    "Опыт 5 лет;",
    "Go.",
    "Будет плюсом",
    "Kafka.",
    "Мы предлагаем:",
    "ДМС.",
    "Преимущества",
    "работы в БКС",
    "Масштаб корпорации",
    "Ключевые навыки",
    "Git",
    "Go",
    "Задайте вопрос работодателю",
    "Он получит его с откликом на вакансию",
    "Где предстоит работать",
    "Москва",
    "Показать на большой карте",
    "Вакансия опубликована 22 декабря 2026 в Москве",
    "Dream Job",
    "Откликнуться",
    "HeadHunter",
]

d = parse_details(BSK, "111")
check("bks.title", d["title"], "AI-native разработчик (senior)")
check("bks.salary", d["salary"], "Уровень дохода не указан")
check("bks.company", d["company"], "БКС IT & Digital")
check("bks.viewers", d["viewers"], "Сейчас эту вакансию смотрят 111 человек")
check("bks.cond", d["cond"],
      "Опыт работы: более 6 лет; Тип занятостиПолная занятость; "
      "Оформление: Трудовой договор; График: 5/2; Рабочие часы: 8; Формат работы: удалённо")
check("bks.remote", d["remote"], True)
check("bks.resp", d["resp"], "Задача одна;\nЗадача две.")
check("bks.req", d["req"], "Опыт 5 лет;\nGo.\nKafka.")
check("bks.offer", d["offer"], "ДМС.")
check("bks.skills", d["skills"], "Git\nGo")
check("bks.loc", d["loc"], "Москва")
check("bks.captcha", d["captcha"], False)

# та же страница БЕЗ строки зрителей — cond режется до «Откликнуться»
no_viewers = [l for l in BSK if not l.startswith("Сейчас эту вакансию")]
d2 = parse_details(no_viewers, "111")
check("bks.nv.cond", d2["cond"], d["cond"])
check("bks.nv.viewers", d2["viewers"], "")
check("bks.nv.remote", d2["remote"], True)
check("bks.nv.req", d2["req"], d["req"])

OLD = [
    "Вакансия Senior Python developer в Москве, работа в компании ТестКом",
    "Сейчас смотрят 5 человек",
    "Senior Python developer",
    "от 150 000 ₽ до 200 000 ₽",
    "Откликнуться",
    "ТестКом",
    "Обязанности",
    "Пишем код.",
    "Требования",
    "Python 5 лет.",
    "Условия",
    "Гибрид; ДМС.",
    "Что мы предлагаем",
    "Офис рядом с метро.",
    "Где работать",
    "Санкт-Петербург",
    "Вакансия опубликована 1 января 2026",
]

d3 = parse_details(OLD, "222")
check("old.title", d3["title"], "Senior Python developer")
check("old.salary", d3["salary"], "от 150 000 ₽ до 200 000 ₽")
check("old.company", d3["company"], "ТестКом")
check("old.viewers", d3["viewers"], "Сейчас смотрят 5 человек")
check("old.cond", d3["cond"], "Гибрид; ДМС.")
check("old.resp", d3["resp"], "Пишем код.")
check("old.req", d3["req"], "Python 5 лет.")
check("old.offer", d3["offer"], "Офис рядом с метро.")
check("old.loc", d3["loc"], "Санкт-Петербург")

OZON = [
    "Руководитель группы разработки Go, Managed Services",
    "Уровень дохода не указан",
    "Опыт работы: более 6 лет",
    "Формат работы: на месте работодателя, удалённо или гибрид",
    "Сейчас эту вакансию смотрят 19 человек",
    "Откликнуться",
    "Ozon Tech",
    "Вы будете",
    "Руководить командой.",
    "Примеры задач",
    "Задача А.",
    "Нам важно",
    "Опыт управления.",
    "Будет плюсом",
    "PaaS.",
    "Работа в Ozon Tech — это",
    "Люди, которым не всё равно.",
    "А ещё",
    "ДМС со стоматологией.",
    "Ключевые навыки",
    "Go",
    "Задайте вопрос работодателю",
    "Где предстоит работать",
    "Москва",
    "Вакансия опубликована 22 декабря 2026 в Москве",
]

d4 = parse_details(OZON, "333")
check("ozon.title", d4["title"], "Руководитель группы разработки Go, Managed Services")
check("ozon.company", d4["company"], "Ozon Tech")
check("ozon.remote", d4["remote"], True)
check("ozon.resp", d4["resp"], "Руководить командой.\nЗадача А.")
check("ozon.req", d4["req"], "Опыт управления.\nPaaS.")
check("ozon.offer", d4["offer"], "Люди, которым не всё равно.\nДМС со стоматологией.")
check("ozon.skills", d4["skills"], "Go")
check("ozon.loc", d4["loc"], "Москва")

d5 = parse_details(["Подтвердите, что вы не робот", "Введите код"], "444")
check("captcha", d5["captcha"], True)

if FAILS:
    print("FAIL (%d):" % len(FAILS))
    for f in FAILS:
        print(" -", f)
    sys.exit(1)
print("OK: все проверки hh_text.parse_details пройдены")
