import { useState } from "react";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Sheet } from "./sheet";

// a repeater row opens its sheet through the address, not a Dialog.Trigger: closing must still return focus
function Page() {
  const [open, setOpen] = useState(false);
  return (
    <>
      <button type="button" onClick={() => setOpen(true)}>BE-HAR-Rijksweg</button>
      <Sheet open={open} onOpenChange={setOpen} title="BE-HAR-Rijksweg">Figures</Sheet>
    </>
  );
}

test("closing the sheet puts focus back on what opened it", async () => {
  render(<Page />);
  const row = screen.getByRole("button", { name: "BE-HAR-Rijksweg" });
  row.focus();
  await userEvent.keyboard("{Enter}");
  expect(await screen.findByRole("dialog", { name: "BE-HAR-Rijksweg" })).toBeInTheDocument();
  await waitFor(() => expect(row).not.toHaveFocus());
  await userEvent.keyboard("{Escape}");
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  expect(row).toHaveFocus();
});
