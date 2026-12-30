# Loods

**Nederlands** | [English](README.en.md)

Laadt je auto op zonnestroom met een **Zaptec Go 2**. Werkt direct met Home Assistant, of met alleen een Zaptec-login en een HomeWizard P1-meter.

[![Voeg Loods toe aan Home Assistant](https://my.home-assistant.io/badges/supervisor_add_addon_repository.svg)](https://my.home-assistant.io/redirect/supervisor_add_addon_repository/?repository_url=https%3A%2F%2Fgithub.com%2FFrankster-NL%2Floods)

Een loods brengt schepen veilig de haven in. Deze Loods doet dat met je laadstroom.

> Versie 0.2.1. Snelladen en de zekeringbewaking zijn in de praktijk gezien op één echte Go 2. Zonneladen, fasewissel en vertrekplannen zijn **alleen in simulatie getest**. Daarom kijkt Loods eerst alleen mee.

## Vergeleken met evcc

evcc ondersteunt honderden apparaten, meerdere laadpunten, thuisaccu's en veel auto's. Heb je dat nodig, gebruik dan evcc. Loods stuurt één laadpaal en doet dit anders:

| | evcc (december 2026) | Loods |
|---|---|---|
| Zaptec-ondersteuning | Sponsortoken nodig | Gratis, MIT-licentie |
| Instellen met Home Assistant | Je voegt elk apparaat of elke entiteit toe | Vindt laadpaal, meter, zon, auto en prijs zelf |
| Schakellimiet van de Go 2 (20 per sessie) | Niet geteld in de Zaptec-driver | Geteld; Loods wacht langer als er minder over zijn |
| Trage meetwaarden van Zaptec | Gebruikt het gemelde laadvermogen | Voorspelt het laadvermogen en controleert dat met de P1-meter |
| Van 1 naar 3 fasen | Verlaagt naar de minimale stroom en schakelt dan | Pauzeert, schakelt, gaat verder |

## Vergeleken met Zaptec Sense

De [Sense](https://www.zaptec.com/charging-solutions/zaptec-sense) van Zaptec zelf bewaakt ook de hoofdzekering en laadt ook op zonneoverschot. Hij wordt door Zaptec ondersteund en heeft geen Home Assistant nodig. Kies Loods als je zon wilt combineren met een vertrektijd, tot een accupercentage wilt laden, een thuisaccu voorrang wilt geven of vanuit Home Assistant wilt sturen. Gebruik ze niet samen op één laadpaal.

## Installeren in Home Assistant

**Vanaf GitHub**

1. Klik bovenaan op de knop **Add app repository to my Home Assistant** en bevestig.
2. Zoek Loods in de App store, installeer hem en start de app.

Werkt de knop niet? Ga naar Instellingen > Apps > App store, kies ⋮ > Repositories en voeg `https://github.com/Frankster-NL/loods` toe.

**Lokaal:** kopieer de map `loods` naar je map met lokale apps. Kies daarna in de App store ⋮ > Controleren op updates.

Volg daarna [de handleiding](loods/DOCS.md).

Loods spreekt Nederlands en Engels en volgt Home Assistant. Wijzigen kan onder **Instellingen > Taal**.

## Zonder Home Assistant OS

```sh
docker compose up -d --build   # pas eerst docker-compose.yaml aan
```

Uitproberen zonder iets aan te sluiten: `cd loods && pip install -r requirements.txt && python -m loods --demo --data /tmp/loods`

## Hoe het in elkaar zit

| Bestand | Taak |
|---|---|
| `controller.py` | Alle regels voor het sturen, zonder verbindingen naar buiten |
| `planner.py` | Goedkoopste kwartieren voor vertrek, met weinig starts |
| `chargers/` | Zaptec via Home Assistant, of rechtstreeks via de cloud |
| `discovery.py` | Vindt meters en prijzen via het Energie-dashboard |
| `i18n.py` | Nederlandse en Engelse namen voor Home Assistant en de export |
| `sim.py` | Huis, zon, auto en een Go 2 met zijn eigenaardigheden, voor tests en demo |

Tests: `pip install pytest && PYTHONPATH=loods:tests pytest tests` (de test van het hele programma heeft mosquitto nodig, de taaltest Node).

De Zaptec-driver is geschreven op basis van [docs.zaptec.com](https://docs.zaptec.com). Er zit geen code van evcc in: de Zaptec-driver van evcc valt niet onder de MIT-licentie.

Loods is een onafhankelijk project en is niet verbonden aan Zaptec of evcc. MIT-licentie.
