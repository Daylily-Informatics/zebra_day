// Carry the control fragment across sign-in using the existing local return path.
const login = new URL(document.getElementById("login-entry").href);
if (/^#asterism-[a-z0-9-]+$/.test(location.hash)) {
  login.searchParams.set("next", login.searchParams.get("next") + location.hash);
}
location.replace(login.href);
