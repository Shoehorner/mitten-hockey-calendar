# Mitten Hockey calendars

Calendar feeds for the games on the [Mitten Hockey schedule](https://mittenhockey.net/schedule/). Subscribe once, and games show up in Outlook, Google Calendar, or Apple Calendar.

## How it works

1. The Schedule page is updated three times a day. This repo doesn't change that page or decide what is on it.
2. When the page changes, Mitten Hockey's server starts [update.yml](.github/workflows/update.yml), which runs [build_feeds.py](build_feeds.py). It reads the public page and turns each game into a calendar event. GitHub's own hourly timer is a backup, because it often runs late or not at all.
3. If anything changed, it publishes the calendars and the subscribe page to GitHub Pages, then saves the games in `games.json`.

There is one calendar for every game, four for groups (pro, college, juniors and NTDP, and international), and one per team.

## Rules it follows

- **If the page can't be read in full, nothing changes.** The number of games found must match the number the page gives for each day. A failed run emails the repo's owner, and the last good calendars stay up.
- **A game keeps its ID** when its time, opponent, or broadcast changes, so calendars update the event instead of adding a second one.
- **Times** are read as Eastern and saved as UTC, so daylight saving time is handled.
- **Finished games keep their start time.** The page replaces it with "Final," so the job remembers it in `games.json`. If the job never saw a game before its final, the run's log says so, and the time can be filled in there by hand.
- **No start time yet:** the game is an all-day event marked "time TBD."
- **Scores** go in the event's notes, not its title.
- Games show as free time and last two and a half hours. Past games stay for 30 days.

## When something changes

- **New league or tournament label on the page:** add it to `GROUPS` in `build_feeds.py`. Until then, its games are only in the every-game calendar.
- **New look for the game cards:** the tests and the update fail until `read_card` is updated.
- **Summer:** GitHub turns off the hourly run after 60 days with no change to the repo. Turn it back on under Actions before the season.
- **Address:** people subscribe to `calendar.mittenhockey.net`. Never change it or rename a calendar file.

Run the tests with `python3 -m unittest discover -s tests`.
