# Loods

[English below](#english)

Loods stuurt een Zaptec Go 2 op je zonneoverschot, bewaakt je hoofdzekering en zorgt dat de auto op tijd klaar is.

## Aan de slag

1. Start de app en open **Loods** in de zijbalk.
2. Loods zoekt in Home Assistant zelf naar je Zaptec-laadpaal, netmeter, zonnepanelen, het accuniveau van de auto en je stroomprijs. Controleer het resultaat onder **Instellingen**.
3. Stel **Hoofdzekering**, **Maximale laadstroom** en **Bruikbare accu van de auto** in. Stond je laadpaal al op een lagere grens, dan houdt Loods die aan.
4. Loods begint met **Kijkt alleen mee**: je ziet wat hij zou doen, maar er verandert niets. Bekijk zo een paar laadsessies.
5. Tik rechtsboven op **Kijkt alleen mee** om Loods te laten sturen. Tik nog eens om los te laten: je oude instellingen komen dan terug.

Geen Zaptec-integratie in Home Assistant? Log in met je Zaptec-account onder **Instellingen > Verbindingen**. Dat account moet eigenaar van de installatie zijn.

## Laadstanden

| Stand | Wat hij doet |
|---|---|
| Alleen zon | Laadt op overschot, van 1,4 kW op één fase tot 11 kW op drie |
| Zon plus minimum | Altijd minstens 6 A, meer als de zon het toelaat |
| Snel | Zo snel als de hoofdzekering toelaat |
| Uit | Laadt niet |

**Op tijd klaar** werkt samen met de twee zonnestanden: het vult aan wat je voor vertrek tekortkomt. Met uurprijzen kiest Loods de goedkoopste kwartieren. Met een vaste prijs laadt hij zo laat als veilig kan, zodat de zon eerst aan de beurt komt.

## Wat Loods naar je laadpaal schrijft

- `maxChargeCurrent` van de laadpaal, hooguit één keer per minuut (direct als de zekering in gevaar is).
- `threeToOnePhaseSwitchCurrent` van de installatie: 0 voor drie fasen, 32 voor één. Tijdens het laden hooguit één keer per 15 minuten.

Loods geeft nooit zelf toestemming om te laden, herstart de laadpaal niet en blijft van andere instellingen af. Sessies, laadpassen en vergoeding via een OCPP-provider in de Zaptec-cloud blijven bij die provider. Controleer bij je eerste sessies of een pauze de vergoeding niet onderbreekt.

## Goed om te weten

- **Relais.** De Go 2 mag 20 keer per sessie schakelen, en een installatie kan lager staan. Loods telt mee, wacht langer als er minder over zijn en stopt met pauzeren als er nog twee zijn. Loskoppelen zet de teller op nul.
- **Hoofdzekering.** Komt een fase binnen de veiligheidsmarge, dan zakt de auto naar minder stroom, tot 6 A. Loods pauzeert pas als een fase langer dan 30 seconden boven de zekeringwaarde blijft, of direct boven 1,2 keer die waarde. Een zekering verdraagt zo'n korte piek. De bewaking loopt via de Zaptec-cloud en duurt een aantal seconden. Ze voorkomt overbelasting in het dagelijks gebruik, maar vervangt niet de zekering of de load balancing die je installateur of netbeheerder eist.
- **Als Loods stopt**, laat hij de laadpaal op minstens 6 A staan, nooit op 0. Crasht hij tijdens een pauze, dan blijft de laadpaal op 0 A tot Loods of jij dat wijzigt. Zet daarom **Watchdog** aan op de pagina van de app, dan start Home Assistant hem opnieuw.
- **Eén stuurman.** Laat evcc, Zaptec Sense, een laadschema of een automatisering niet dezelfde laadpaal sturen.
- **Native OCPP** (rechtstreeks vanuit de laadpaal) blokkeert fasewissel. OCPP via de Zaptec-cloud niet.
- **Net ingeplugd.** De Zaptec-cloud meldt een nieuwe auto na een paar seconden. Wijzig je precies dan de stand, dan kan er één keer van fase gewisseld worden terwijl de auto op 6 A start.
- **Geen meterdata.** Na 60 seconden zonder meterstanden gaat Loods terug naar 6 A.

## Entiteiten

Met de Mosquitto-app maakt Loods een apparaat aan met: laadstand, aan het roer, vertrekplan, status, ingestelde stroom, fasen, zonneoverschot, laadvermogen, zonaandeel en resterende schakelingen. De namen volgen de taal van Loods, de entiteit-id's zoals `select.loods_mode` niet. Gebruik in automatiseringen het attribuut `code` van de statussensor.

---

## English

*Loods* is Dutch for harbour pilot. It steers a Zaptec Go 2 on your solar surplus, guards your main fuse and gets the car ready on time.

### Getting started

1. Start the app and open **Loods** in the sidebar.
2. Loods looks for your Zaptec charger, grid meter, solar panels, car battery level and electricity price in Home Assistant. Check the result under **Settings**.
3. Set **Main fuse**, **Maximum charge current** and **Usable battery size of the car**. If your charger already had a lower limit, Loods keeps it when it takes control.
4. Loods starts in **Observing only**: it shows what it would do and changes nothing. Watch a session or two.
5. Tap **Observing only** at the top right to let it take control. Tap again to release: your old charger settings come back.

No Zaptec integration in Home Assistant? Log in with your Zaptec account under **Settings > Connections**. It needs owner rights on the installation.

### Modes

| Mode | What it does |
|---|---|
| Sun only | Charges on surplus, from 1.4 kW on one phase to 11 kW on three |
| Sun plus minimum | Always at least 6 A, more when the sun allows |
| Fast | As fast as the main fuse allows |
| Off | Does not charge |

**Ready on time** works alongside the two sun modes: it fills the gap before your departure time. With hourly prices it picks the cheapest quarter-hours; with a flat price it charges as late as is safe, so the sun gets its chance first.

### What Loods writes to your charger

- `maxChargeCurrent` of the charger, at most once a minute (immediately to protect the fuse).
- `threeToOnePhaseSwitchCurrent` of the installation: 0 for three phases, 32 for one. At most once per 15 minutes while charging.

It never authorises a session, restarts the charger or touches other settings. Sessions, cards and reimbursement through an OCPP provider in the Zaptec cloud stay with that provider.

### Good to know

- **Relays.** The Go 2 allows 20 switching operations per session, and an installation can be set lower. Loods counts them, waits longer as they run out, and stops pausing with two left. Unplugging resets the count.
- **Main fuse.** When a phase gets within the safety margin, the car drops to a lower current, down to 6 A. Loods only pauses when a phase stays above the fuse rating for more than 30 seconds, or at once above 1.2 times that rating. A fuse tolerates such a short peak. The guard works through the Zaptec cloud and takes several seconds. It prevents overload in daily use; it does not replace the fuse, or load balancing that your installer or grid operator requires.
- **If Loods stops**, it leaves the charger at 6 A at the least, never at 0. If it crashes while paused, the charger stays at 0 A until Loods or you change it. Turn on **Watchdog** on the app page so Home Assistant restarts it.
- **One captain.** Do not let evcc, Zaptec Sense, a scheduled charging mode or an automation steer the same charger.
- **Native OCPP** (box-level) blocks phase switching. OCPP through the Zaptec cloud does not.
- **Just plugged in.** Zaptec's cloud reports a new car after a few seconds. If you change the mode in exactly that moment, one phase switch can happen while the car is starting at 6 A.
- **Meter lost.** After 60 seconds without grid readings Loods drops to 6 A.

### Entities

With the Mosquitto app installed, Loods adds a device with: mode, in control, departure plan, status, target current, phases, surplus, charge power, solar share and relay operations left. Names follow the language of Loods, entity ids such as `select.loods_mode` do not. For automations, use the attribute `code` of the status sensor.
