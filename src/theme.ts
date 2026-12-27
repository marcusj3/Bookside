export const palette = {
  background:"#191824", card:"#29263b", text:"#f6f4ff", muted:"#c7c2d9",
  accent:"#ceb5ff", track:"#534c69", primary:"#6841ad",
};

export const homeStyles = `
/* Keep Steam's track geometry, animation and handle. Older themes fall back to the native track. */
.bookside-level [class*="SliderTrack"]{filter:hue-rotate(42deg) brightness(1.15)}

/* Keep the player and utility controls in one flow, independent of Steam's row spacing. */
.bookside-player-stack,.bookside-tools-stack{
  display:grid;grid-template-columns:minmax(0,1fr);grid-auto-rows:max-content;gap:12px;
  width:100%;min-width:0;flex:none;box-sizing:border-box
}
.bookside-player-stack > *,.bookside-tools-stack > *{min-width:0;box-sizing:border-box;margin:0!important;height:auto!important}
.bookside-player-stack .bookside-actions button{margin:0!important}
.bookside-player-stack .bookside-actions span,.bookside-tools-stack button.bookside-action span{min-width:0;overflow-wrap:anywhere}
.bookside-player{background:${palette.card};color:${palette.text};padding:12px;border-radius:10px}
.bookside-player .bookside-transport button{background:transparent!important;box-shadow:none!important;transform:none!important}
.bookside-player .bookside-transport button:is(:hover,:focus-visible,.gpfocus,.gpfocuswithin){
  background:#493966!important;color:${palette.text}!important
}
.bookside-player .bookside-transport button[aria-label="Sync now"]{outline:none!important}
.bookside-player .bookside-transport button:is(:hover,:focus-visible,.gpfocus,.gpfocuswithin) svg{color:${palette.accent}}
.bookside-player button:disabled{color:${palette.muted}!important;opacity:.85}
.bookside-actions{display:flex;gap:8px;width:100%;align-items:stretch}
button.bookside-action{
  display:flex!important;align-items:center;justify-content:flex-start;gap:10px;
  width:100%;min-width:0!important;min-height:44px!important;height:auto!important;
  padding:9px 12px!important;box-sizing:border-box;white-space:normal!important;
  font-size:14px!important;font-weight:600!important;text-align:left;line-height:1.3!important;
  background:${palette.card}!important;color:${palette.text}!important;border:0!important;
  border-radius:8px!important;box-shadow:none!important;transform:none!important;text-shadow:none!important
}
button.bookside-action svg{flex:none;color:${palette.accent}}
button.bookside-action.primary{flex:1;background:${palette.primary}!important}
button.bookside-action.primary svg{color:white}
button.bookside-action.secondary{width:auto!important;flex:none}
button.bookside-action:disabled{color:${palette.muted}!important;opacity:1!important;border:1px dashed ${palette.track}!important}
button.bookside-action:not(:disabled):hover{filter:brightness(1.2)}
button.bookside-action::before,button.bookside-action::after,.bookside-player button::before,.bookside-player button::after{display:none!important}
button.bookside-action:is(:focus-visible,.gpfocus,.gpfocuswithin),
.bookside-player button:not([aria-label="Sync now"]):is(:focus-visible,.gpfocus,.gpfocuswithin){
  outline:2px solid ${palette.accent}!important;outline-offset:-2px;border-radius:8px
}
.bookside-reset{display:flex;justify-content:center;width:100%}
.bookside-reset button.bookside-action{
  width:auto!important;min-height:44px!important;padding:0 12px!important;
  border:5px solid transparent!important;background:#302940!important;background-clip:padding-box!important;
  color:#decaff!important;border-radius:13px!important;font-size:13px!important;gap:7px
}
.bookside-reset button.bookside-action:disabled{opacity:.58!important}
.bookside-reset button.bookside-action:is(:focus-visible,.gpfocus,.gpfocuswithin){
  outline-offset:-5px;background-color:#493966!important;color:white!important
}
.bookside-source{
  display:flex;align-items:center;gap:10px;background:${palette.card};border-radius:8px;
  width:100%;min-height:44px;padding-left:12px;box-sizing:border-box;font-size:13px;color:${palette.muted}
}
.bookside-picker{flex:1;min-width:0}
.bookside-picker > *,.bookside-picker button{min-width:0!important;width:100%!important;box-sizing:border-box}
.bookside-picker button{
  display:flex!important;align-items:center;justify-content:flex-end;min-height:44px!important;
  background:transparent!important;color:${palette.text}!important;box-shadow:none!important;
  font-size:14px!important;padding:0 10px!important
}
.bookside-picker button::before,.bookside-picker button::after{display:none!important}
.bookside-source:focus-within,.bookside-source:has(.gpfocus){outline:2px solid ${palette.accent};outline-offset:-2px}
.bookside-picker button > *{min-width:0}
.bookside-source-name{display:block;overflow:hidden;white-space:nowrap;text-overflow:ellipsis;text-align:right}
`;
