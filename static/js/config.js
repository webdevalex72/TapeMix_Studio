// static/js/config.js
// Единое место для пользовательских констант и пресетов интерфейса.
// Никаких хардкоженных моделей деки/роутера внутри модулей логики или вёрстки.

export const APP_CONFIG = Object.freeze({
    prefsStorageKey: "tapemix_prefs",
    prefsVersion: 1,

    defaultTapePreset: "2790",
    defaultCustomLimit: "46:30",
    defaultGapSec: 0,
    nearLimitThresholdSec: 45,
    catalogSearchLimit: 100,

    keeneticUrl: "http://192.168.1.1",
    keeneticLabel: "Keenetic (192.168.1.1) ↗",

    jcard: Object.freeze({
        defaultArtist: "ARTIST",
        defaultSubtitle: "Selected Works",
        sourceLabel: "Lossless / FLAC",
        chainLabel: "Pioneer N-50A → Sony TC-K970ES",
        lineWidth: 40,
    }),
});