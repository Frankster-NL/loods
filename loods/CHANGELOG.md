# Changelog

## 0.3.0

Na een dag laden met een echte Go 2. / After a day of charging with a real Go 2.

**Nederlands**

- **Veel minder pauzes.** Binnen de veiligheidsmarge zakt de auto naar 6 A in plaats van te stoppen. Loods pauzeert pas als een fase langer dan 30 seconden boven de hoofdzekering komt, of direct boven 1,2 keer die waarde.
- Loods volgt de auto nu op de slimme meter in plaats van op de tragere cijfers van Zaptec. Een auto die net begint te laden wordt niet meer aangezien voor verbruik van het huis.
- Een verouderde waarde uit de Zaptec-cloud leidt niet meer tot onnodig bijsturen.
- Na een dip gaat de laadstroom weer helemaal terug naar het maximum.
- "De auto is klaar" heet nu "De auto neemt geen stroom", want hij kan ook zelf pauzeren.

**English**

- **Far fewer pauses.** Within the safety margin the car drops to 6 A instead of stopping. Loods only pauses when a phase stays above the main fuse for more than 30 seconds, or at once above 1.2 times its rating.
- Loods now follows the car on the smart meter instead of on Zaptec's slower figures. A car that has just started charging is no longer mistaken for house load.
- An outdated value from the Zaptec cloud no longer causes needless corrections.
- After a dip the charge current returns to the full maximum.
- "The car is done" now reads "The car takes no power", as it may also be pausing by itself.

## 0.2.0

**Nederlands**

- Handleiding, app-beschrijving, Home Assistant-entiteiten en CSV-export nu ook in het Nederlands.
- De taal volgt Home Assistant en is te wijzigen onder Instellingen > Taal.
- Entiteit-id's zijn vast en veranderen niet mee met de taal.
- Duidelijkere foutmeldingen.

**English**

- Manual, app description, Home Assistant entities and CSV export now also in Dutch.
- The language follows Home Assistant and can be changed under Settings > Language.
- Entity ids are fixed and do not change with the language.
- Clearer error messages.

## 0.1.0

First version: Zaptec Go 2 through Home Assistant or a Zaptec login, solar charging with
1/3-phase switching, relay budget, main fuse guard, departure plan with hourly prices,
sessions with solar share, MQTT entities, Dutch and English interface, observe-only start.
