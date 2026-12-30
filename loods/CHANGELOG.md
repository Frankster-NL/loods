# Changelog

## 0.2.1

**Nederlands**

- Een auto die net begint te laden wordt niet meer aangezien voor verbruik van het huis. Daardoor kon Loods direct na het inpluggen onnodig pauzeren.
- Na een dip gaat de laadstroom weer helemaal terug naar het maximum, in plaats van 1 A eronder te blijven.
- De melding over de hoofdzekering toont nu de grens inclusief je veiligheidsmarge.

**English**

- A car that has just started charging is no longer mistaken for house load, which could cause a needless pause right after plugging in.
- After a dip the charge current returns to the full maximum instead of staying 1 A below.
- The main fuse message now shows the limit including your safety margin.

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
