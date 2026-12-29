// Confirm-with-consequences dialog. Resolves true only when the action button is pressed.
import { button, el } from "./common.js";

export function confirmAction({ title, message, action, danger = false }) {
  return new Promise((resolve) => {
    const dlg = el("dialog", "", "modal", { "aria-labelledby": "confirmTitle", "aria-describedby": "confirmMessage" });
    let ok = false;
    const cancel = button("Cancel", "btn", () => dlg.close(), { autofocus: true });
    const accept = button(action, danger ? "btn danger solid" : "btn primary", () => {
      ok = true;
      dlg.close();
    });
    const foot = el("div", "", "modal-foot");
    foot.append(cancel, accept);
    dlg.append(el("h2", title, "", { id: "confirmTitle" }), el("p", message, "", { id: "confirmMessage" }), foot);
    dlg.addEventListener("close", () => {
      dlg.remove();
      resolve(ok);
    });
    document.body.append(dlg);
    dlg.showModal();
  });
}
