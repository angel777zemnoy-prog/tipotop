# Release handoff

Date: 2026-08-27

## Current release file

`5 typing-trainer(3).html`

## Applied change

When the player types an incorrect character on the Ecobot path, the Ecobot now returns to the previous character position with the tumble animation. At the first character it remains at position zero.

## Existing functionality found

- Browser-only HTML application.
- Main typing trainer with level map.
- Ecobot paths with keyboard highlighting, hop animation, stumble animation, sound, and speech synthesis.
- Progress storage uses `localStorage`, with optional `window.storage` fallback.
- The release version already contains wardrobe, rewards, and leaderboard UI.

## Release checks still required

1. Open the HTML in Chromium, Firefox, and Edge.
2. Verify a new player name and an existing player name survive reloads.
3. Verify correct key input advances the highlighted character and makes the Ecobot hop.
4. Verify incorrect input tumbles the Ecobot and returns to the previous character.
5. Verify the app still works when speech synthesis, cloud storage, or external fonts are unavailable.

No other source files were changed in this pass.
