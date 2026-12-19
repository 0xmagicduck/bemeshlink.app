import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { setLanguage } from "@/lib/i18n";
import { Term } from "./Term";
import { glossary } from "@/lib/glossary";

test("a term opens its definition and Escape closes it", async () => {
  setLanguage("en", {});
  render(<p>Measured as <Term id="snr">SNR</Term> at the observer.</p>);
  const term = screen.getByRole("button", { name: "SNR: definition" });
  expect(term).toHaveAttribute("aria-expanded", "false");
  await userEvent.click(term);
  expect(term).toHaveAttribute("aria-expanded", "true");
  expect(screen.getByRole("dialog")).toHaveTextContent(glossary().snr[1]);
  await userEvent.keyboard("{Escape}");
  expect(screen.queryByRole("dialog")).toBeNull();
});

test("definitions are read in the page language", () => {
  setLanguage("fr", { "Hop": "Saut" });
  expect(glossary().hop[0]).toBe("Saut");
  setLanguage("en", {});
});
