import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { NextClosureCard } from "./NextClosureCard";
import type { ClosureWindow } from "@/lib/types";

const window: ClosureWindow = {
  gate_id: "LC-250",
  predicted_close: "2026-07-15T09:35:00Z", // 15:05 IST
  predicted_open: "2026-07-15T09:47:00Z", // 15:17 IST
  p90_open: "2026-07-15T09:52:00Z",
  duration_s: 720,
  p90_duration_s: 1020,
  train_numbers: ["47234"],
  train_names: ["Secunderabad - Medchal MMTS"],
  confidence: "MEDIUM",
  merged_count: 1,
};

describe("NextClosureCard", () => {
  it("formats a window's close time and duration in IST", () => {
    render(<NextClosureCard window={window} />);
    expect(screen.getByText(/Next closure/i)).toBeInTheDocument();
    // 09:35Z -> 15:05 IST
    expect(screen.getByText(/15:05/)).toBeInTheDocument();
    // 720s -> 12 min
    expect(screen.getByText(/12 min/)).toBeInTheDocument();
  });

  it("shows an empty state when there is no window", () => {
    render(<NextClosureCard window={null} />);
    expect(screen.getByText(/No closures expected/i)).toBeInTheDocument();
  });

  it("never claims an all-clear when closure data could not be loaded", () => {
    render(<NextClosureCard window={null} unavailable />);
    expect(screen.queryByText(/No closures expected/i)).not.toBeInTheDocument();
    expect(screen.getByText(/available right now/i)).toBeInTheDocument();
  });
});
