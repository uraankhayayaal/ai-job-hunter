import { describe, expect, it } from "vitest";
import { keywordsToString, parseKeywords } from "@/lib/prefs";

describe("parseKeywords", () => {
  it("разбирает «slot: kw1, kw2; slot2: kw3»", () => {
    expect(parseKeywords("R1: go, k8s; R2: python, ai")).toEqual({
      R1: ["go", "k8s"],
      R2: ["python", "ai"],
    });
  });

  it("пустая строка → пустой объект", () => {
    expect(parseKeywords("")).toEqual({});
  });

  it("фрагменты без «:» и пустые ключи игнорируются", () => {
    expect(parseKeywords("go, k8s; : x; R1:")).toEqual({});
  });

  it("лишние пробелы обрезаются", () => {
    expect(parseKeywords("  R1 :  go ,  k8s  ")).toEqual({ R1: ["go", "k8s"] });
  });
});

describe("keywordsToString", () => {
  it("обратно в «slot: kw1, kw2; …»", () => {
    expect(keywordsToString({ R1: ["go", "k8s"], R2: ["python"] })).toBe(
      "R1: go, k8s; R2: python",
    );
  });

  it("пустой объект → пустая строка", () => {
    expect(keywordsToString({})).toBe("");
  });
});
