/** Light / dark appearance: "auto" follows the system; the choice is remembered in this browser. */
export type ThemeChoice = "auto" | "light" | "dark";

const KEY = "mustang.theme";

export function getTheme(): ThemeChoice {
  try {
    const v = localStorage.getItem(KEY);
    if (v === "light" || v === "dark") return v;
  } catch {
    /* storage can be blocked; fall back to the system setting */
  }
  return "auto";
}

export function applyTheme(choice: ThemeChoice): void {
  const root = document.documentElement;
  if (choice === "auto") root.removeAttribute("data-theme");
  else root.setAttribute("data-theme", choice);
}

export function setTheme(choice: ThemeChoice): void {
  try {
    if (choice === "auto") localStorage.removeItem(KEY);
    else localStorage.setItem(KEY, choice);
  } catch {
    /* the choice still applies for this session */
  }
  applyTheme(choice);
}
