-- 3ds Max 2025 and newer ask every plug-in for its menus with this callback.
callbacks.removeScripts id:#renderHubMenu
function renderHubRegisterMenu =
(
    local bar = (callbacks.notificationParam()).mainMenuBar
    local hub = bar.CreateSubMenu "F49408F0-58C0-41DF-83E0-F3524ED3A5BD" "Render Hub"
    hub.CreateAction "1B5B6F8E-363C-4CEE-AAD7-5609BB4BCCA4" 647394 "RenderHub_Open`Render Hub" title:"Render cameras"
)
callbacks.addScript #cuiRegisterMenus renderHubRegisterMenu id:#renderHubMenu
