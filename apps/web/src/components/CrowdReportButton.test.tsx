import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

const postReport = vi.fn();
vi.mock("@/lib/api", async () => {
  const actual = await vi.importActual<typeof import("@/lib/api")>("@/lib/api");
  return { ...actual, postReport: (...args: unknown[]) => postReport(...args), GATE_ID: "LC-250" };
});
vi.mock("@/lib/deviceId", () => ({ getDeviceId: () => "test-device-uuid" }));

import { CrowdReportButton } from "./CrowdReportButton";

afterEach(() => postReport.mockReset());

describe("CrowdReportButton", () => {
  it("disables the closed button after a report and shows confirmation", async () => {
    postReport.mockResolvedValue({
      accepted: true,
      confirms_in_window: 3,
      threshold: 2,
      retry_after_s: null,
    });
    const user = userEvent.setup();
    render(<CrowdReportButton />);

    const closedBtn = screen.getByRole("button", { name: /gate is closed/i });
    await user.click(closedBtn);

    expect(postReport).toHaveBeenCalledWith("LC-250", "test-device-uuid", "DOWN");
    await waitFor(() => expect(closedBtn).toBeDisabled());
    await waitFor(() =>
      expect(screen.getByText(/you and 2 others reported this/i)).toBeInTheDocument(),
    );
  });
});
