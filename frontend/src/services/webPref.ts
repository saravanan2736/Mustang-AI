/**
 * Web access is allowed once ("Allow" on the first question); after that new chats start with it on, so the model
 * can look things up by itself. It can still be turned off per chat. Kept in this browser/app only.
 */
const KEY = "mustang.webAllowed";

export function webAllowed(): boolean {
  try {
    return localStorage.getItem(KEY) === "1";
  } catch {
    return false;
  }
}

export function setWebAllowed(allowed: boolean): void {
  try {
    if (allowed) localStorage.setItem(KEY, "1");
    else localStorage.removeItem(KEY);
  } catch {
    /* storage can be blocked; the choice then applies to this chat only */
  }
}
