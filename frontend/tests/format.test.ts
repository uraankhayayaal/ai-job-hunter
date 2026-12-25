import { describe, expect, it } from "vitest";
import { fmtDate, fmtDateTime, fmtTime, relevanceClass, statusClass } from "@/lib/format";

describe("fmtDate", () => {
  it("возвращает «—» для null/undefined/пусто", () => {
    expect(fmtDate(null)).toBe("—");
    expect(fmtDate(undefined)).toBe("—");
    expect(fmtDate("")).toBe("—");
  });

  it("форматирует ISO-дату в ru-RU", () => {
    expect(fmtDate("2026-12-24T10:00:00Z")).toMatch(/\d{2}\.\d{2}\.\d{4}/);
  });

  it("возвращает исходную строку при невалидной дате", () => {
    expect(fmtDate("не дата")).toBe("не дата");
  });
});

describe("fmtDateTime / fmtTime", () => {
  it("возвращает «—» для null", () => {
    expect(fmtDateTime(null)).toBe("—");
    expect(fmtTime(undefined)).toBe("—");
  });

  it("fmtDateTime содержит дату и время", () => {
    const s = fmtDateTime("2026-12-24T10:30:00Z");
    expect(s).toMatch(/\d{2}\.\d{2}\.\d{4}/);
    expect(s).toMatch(/\d{2}:\d{2}/);
  });

  it("fmtTime содержит секунды", () => {
    expect(fmtTime("2026-12-24T10:30:45Z")).toMatch(/\d{2}:\d{2}:\d{2}/);
  });
});

describe("statusClass", () => {
  it("маппит статусы вакансий/откликов/джоб на цвета", () => {
    expect(statusClass("оффер")).toBe("badge-success");
    expect(statusClass("отказ")).toBe("badge-danger");
    expect(statusClass("рассматриваю")).toBe("badge-warning");
    expect(statusClass("отклик")).toBe("badge-accent");
    expect(statusClass("done")).toBe("badge-success");
    expect(statusClass("needs_captcha")).toBe("badge-danger");
  });

  it("пусто для неизвестных и null", () => {
    expect(statusClass(null)).toBe("");
    expect(statusClass("что-то новое")).toBe("");
    expect(statusClass("не просмотрена")).toBe("");
  });
});

describe("relevanceClass", () => {
  it("маппит релевантность", () => {
    expect(relevanceClass("высокая")).toBe("badge-success");
    expect(relevanceClass("средняя")).toBe("badge-warning");
    expect(relevanceClass("низкая")).toBe("badge-danger");
    expect(relevanceClass(null)).toBe("");
    expect(relevanceClass("не оценена")).toBe("");
  });
});
