Build a dashboard called "Starlink edge fleet" so the on-call team can see this
without asking. Put it in three sections, from the top:

1. "Fleet coverage":
   - A custom panel with one card per site that shows its coverage signal. Draw
     a large satellite dish: a bowl that opens upward on a short pole, with
     signal rings that grow out of the bowl toward the sky and fade, and five
     signal bars next to it. Use each site's drop rate over the last 10 minutes:
     the less it dropped, the more bars are lit. Color each card by its cause
     over the last 10 minutes, using our rules: an active dish alert means
     "Dish alert" (red), otherwise obstruction above 1% means "Obstruction"
     (orange), otherwise a drop rate above 2% means "Weather" (blue), otherwise
     "OK" (green). Healthy sites pulse slowly; sites with a problem flicker.
   - A chart of bad minutes per site, split by likely cause with the same rules.
     A minute is bad when one of the rules matches in it, and counts once.
2. "Trends": drop rate, obstruction and dish power per site over time.
3. "Dish alerts": a list of the dish alerts that fired, with the site and when.

Open it on the last 2 hours.
