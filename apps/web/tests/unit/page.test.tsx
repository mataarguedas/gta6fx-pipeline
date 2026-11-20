import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import HomePage from "@/app/page";

describe("HomePage placeholder", () => {
  it("renders the product title as the page heading", () => {
    render(<HomePage />);
    expect(
      screen.getByRole("heading", { level: 1, name: "GTA 6 Effect Tracker" }),
    ).toBeInTheDocument();
  });
});
