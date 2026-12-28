import {palette} from "./theme";
// Scope Steam's default button overrides to the library, including gamepad focus.
export const libraryStyles = `
.bookside-library{
  --bs-bg:${palette.background};--bs-card:${palette.card};--bs-text:${palette.text};--bs-muted:${palette.muted};
  --bs-accent:${palette.accent};--bs-nav:54px;
  background:var(--bs-bg);color:var(--bs-text);width:100%;min-width:0;box-sizing:border-box
}
.bookside-library button{
  min-width:0!important;min-height:0!important;box-sizing:border-box!important;
  border:none!important;background:transparent!important;color:inherit!important;
  box-shadow:none!important;transform:none!important;text-shadow:none!important;
  border-radius:7px!important;font-family:inherit;line-height:1.3!important
}
.bookside-library button::before,.bookside-library button::after{display:none!important}
.bookside-library :is(button,input,[tabindex]){scroll-margin-top:calc(var(--bs-nav) + 42px)}
.bookside-library button:not(:disabled):hover{background:#ffffff0e!important}
.bookside-library :is(button,.bookside-cached):is(:focus-visible,.gpfocus,.gpfocuswithin){
  outline:2px solid var(--bs-accent)!important;outline-offset:-2px
}
.bookside-library button:disabled{color:var(--bs-muted)!important;opacity:.85}
.bookside-library .bookside-nav{
  position:sticky;top:0;z-index:6;padding:5px 0;box-sizing:border-box;
  background:var(--bs-bg);box-shadow:0 4px 8px -6px #0009
}
.bookside-nav-row,.bookside-sorts{display:flex;align-items:center;gap:4px}
.bookside-nav-row button{
  display:flex!important;align-items:center;justify-content:center;gap:7px;
  height:44px!important;padding:0 7px!important;font-weight:600!important;
  font-size:13px!important;white-space:nowrap
}
.bookside-nav-row .bookside-back{flex:1;justify-content:flex-start;color:var(--bs-accent)!important}
.bookside-nav-row svg{flex:none}
.bookside-nav-row .bookside-refresh{background:var(--bs-card)!important;padding:0 11px!important}
.bookside-nav-row button[aria-expanded=true]{color:var(--bs-accent)!important}
.bookside-refresh-options{margin-top:5px;padding:3px;background:var(--bs-card);border-radius:9px}
.bookside-refresh-options button{
  display:flex!important;align-items:center;gap:12px;width:100%;height:auto!important;
  padding:10px!important;text-align:left;font-size:14px!important;white-space:normal!important
}
.bookside-refresh-options svg{color:var(--bs-accent);flex:none}
.bookside-refresh-options small,.bookside-group small{
  display:block;color:var(--bs-muted);font-weight:400;font-size:12px;line-height:1.45
}
.bookside-library .bookside-sorts{background:#110f1d;padding:3px;border-radius:9px;margin:6px 0}
.bookside-sorts .bookside-sort{height:38px!important;font-size:13px!important;color:var(--bs-muted)!important;font-weight:600!important}
.bookside-sorts button.bookside-sort[aria-pressed=true]{background:var(--bs-accent)!important;color:#211333!important}
.bookside-sorts button.bookside-sort[aria-pressed=true]:is(:focus-visible,.gpfocus,.gpfocuswithin){outline-color:#311d4b!important;outline-offset:-4px}
.bookside-heading{
  position:sticky;top:var(--bs-nav);z-index:2;background:var(--bs-bg);color:var(--bs-accent);
  display:flex;align-items:center;gap:10px;font-size:14px;font-weight:650;
  padding:9px 3px;line-height:20px
}
.bookside-heading i{flex:1;height:1px;background:${palette.track}}
.bookside-heading small,.bookside-group small{color:var(--bs-muted);font-size:12px;font-weight:400;white-space:nowrap}
.bookside-library button.bookside-group{width:100%;display:flex!important;align-items:center;gap:8px;
  text-align:left;white-space:normal!important;height:auto!important;min-height:44px!important;
  padding:8px 4px!important;font-size:14px!important;font-weight:600!important}
.bookside-library .bookside-book{background:var(--bs-card);border-radius:9px;margin-bottom:6px;overflow:hidden}
@keyframes bookside-opening-spin{to{transform:rotate(360deg)}}
.bookside-library button.bookside-card[aria-busy="true"]{opacity:1!important;color:var(--bs-text)!important}
.bookside-opening{display:inline-flex;letter-spacing:-.2px;max-width:100%;white-space:normal;overflow-wrap:anywhere;align-items:center;gap:5px;vertical-align:middle;color:var(--bs-accent)}
.bookside-opening i{flex:none;width:11px;height:11px;box-sizing:border-box;border-radius:50%;border:2px solid currentColor;border-right-color:transparent;animation:bookside-opening-spin .8s linear infinite}
@media(prefers-reduced-motion:reduce){.bookside-opening i{display:none}}
.bookside-library button.bookside-card{height:auto!important;padding:9px!important;text-align:left}
.bookside-library .bookside-cached{flex:1;min-width:0;padding:9px;border-radius:8px}
.bookside-library :is(button.bookside-trash,button.bookside-download){
  flex:0 0 42px!important;width:42px!important;height:44px!important;
  padding:0!important;margin-right:3px!important;color:var(--bs-muted)!important
}
.bookside-library button.bookside-download{color:var(--bs-accent)!important}
.bookside-library button.bookside-trash:is(:hover,:focus-visible,.gpfocus,.gpfocuswithin){color:#ffaaa4!important}
.bookside-library .bookside-note{font-size:12px;line-height:1.45;color:var(--bs-muted);padding:4px 2px}
`;
