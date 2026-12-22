// static/js/ui/jcard_modal.js
// Модальное окно генерации и копирования текста вкладыша J-card.

import { APP_CONFIG } from "../config.js";
import { buildJCardText } from "../domain/jcard.js";
import { $ } from "./dom.js";
import { openModal } from "./modal.js";
import { toast } from "./toast.js";

/**
 * @param {{ store: ReturnType<import("../store.js").createStore> }} deps
 */
export function initJCardModal({ store }) {
    const artistInput = $("jcardArtist");
    const subtitleInput = $("jcardSubtitle");
    const outputEl = $("jcardOutput");

    function render() {
        const { sideA, sideB } = store.getState();
        outputEl.textContent = buildJCardText({
            sideA,
            sideB,
            artist: artistInput?.value || "",
            subtitle: subtitleInput?.value || "",
            config: APP_CONFIG.jcard,
        });
    }

    $("btnJCard")?.addEventListener("click", () => {
        render();
        openModal("jcardModal");
    });
    artistInput?.addEventListener("input", render);
    subtitleInput?.addEventListener("input", render);

    $("btnCopyJCard")?.addEventListener("click", async () => {
        try {
            await navigator.clipboard.writeText(outputEl.textContent || "");
            toast("Текст J-card скопирован в буфер обмена.", "ok");
        } catch (err) {
            toast(`Не удалось скопировать: ${err.message}`, "err");
        }
    });
}
