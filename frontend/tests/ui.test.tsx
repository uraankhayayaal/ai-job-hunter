import { describe, expect, it } from "vitest";
import { render, screen } from "@testing-library/react";
import { Empty, Loading, RelevanceBadge, SourceBadge, StatusBadge } from "@/components/ui";

describe("StatusBadge", () => {
  it("рендерит статус с классом цвета", () => {
    render(<StatusBadge status="оффер" />);
    const el = screen.getByText("оффер");
    expect(el).toHaveClass("badge", "badge-success");
  });

  it("пустой статус → «—» без цвета", () => {
    render(<StatusBadge status={null} />);
    const el = screen.getByText("—");
    expect(el.className).toBe("badge");
  });
});

describe("RelevanceBadge", () => {
  it("высокая → badge-success", () => {
    render(<RelevanceBadge relevance="высокая" />);
    expect(screen.getByText("высокая")).toHaveClass("badge-success");
  });

  it("низкая → badge-danger", () => {
    render(<RelevanceBadge relevance="низкая" />);
    expect(screen.getByText("низкая")).toHaveClass("badge-danger");
  });
});

describe("SourceBadge", () => {
  it("habr → badge-accent", () => {
    render(<SourceBadge source="habr" />);
    expect(screen.getByText("habr")).toHaveClass("badge", "badge-accent");
  });

  it("getmatch → badge-info", () => {
    render(<SourceBadge source="getmatch" />);
    expect(screen.getByText("getmatch")).toHaveClass("badge", "badge-info");
  });

  it("hh / пусто → badge без цвета", () => {
    render(<SourceBadge source={null} />);
    const el = screen.getByText("hh");
    expect(el.className).toBe("badge");
  });
});

describe("Loading / Empty", () => {
  it("Loading — кастомный текст", () => {
    render(<Loading text="Ждём…" />);
    expect(screen.getByText("Ждём…")).toBeInTheDocument();
  });

  it("Empty — текст по умолчанию", () => {
    render(<Empty />);
    expect(screen.getByText("Пусто")).toBeInTheDocument();
  });
});
