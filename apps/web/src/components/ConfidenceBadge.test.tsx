import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { ConfidenceBadge } from "./ConfidenceBadge";

describe("ConfidenceBadge", () => {
  it("renders each level with its data-level attribute", () => {
    for (const level of ["HIGH", "MEDIUM", "LOW"] as const) {
      const { unmount } = render(<ConfidenceBadge level={level} />);
      const badge = screen.getByLabelText(new RegExp(`Confidence`, "i"));
      expect(badge).toHaveAttribute("data-level", level);
      unmount();
    }
  });

  it("uses a sensor-specific tooltip for HIGH/sensor", () => {
    render(<ConfidenceBadge level="HIGH" source="sensor" />);
    const badge = screen.getByLabelText(/Confidence/i);
    expect(badge.getAttribute("title")?.toLowerCase()).toContain("sensor");
  });
});
