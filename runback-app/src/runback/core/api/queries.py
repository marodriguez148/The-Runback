"""GraphQL queries for start.gg (SPEC §4).

Every paginated query declares `$page` and `$perPage`, as `StartGGClient.paginate` needs.
The operation names (`TournamentSearch`, ...) are also how the fixture recorder and the
test fixture server tell the queries apart, so keep them stable.

Field names were taken from the start.gg schema reference; see PROGRESS.md
"Confirmed start.gg schema facts" for which ones have been checked against the live API.
"""

TOURNAMENT_FIELDS = """
fragment TournamentFields on Tournament {
  id
  slug
  name
  startAt
  endAt
  city
  addrState
  isOnline
  numAttendees
  owner { id }
}
"""

# `type` and `teamRosterSize` are what `parse.parse_event` uses to decide singles.
EVENT_FIELDS = """
fragment EventFields on Event {
  id
  name
  slug
  state
  numEntrants
  startAt
  type
  teamRosterSize { minPlayers maxPlayers }
  videogame { id }
}
"""

# Entrant -> participants -> player, as both standings and sets need it.
# `user` is null for guest/unlinked entrants.
ENTRANT_FIELDS = """
fragment EntrantFields on Entrant {
  id
  participants {
    gamerTag
    prefix
    player { id gamerTag prefix }
    user { slug }
  }
}
"""

# `$filter` is a `TournamentPageFilter` built by the caller with only the keys it needs
# (`name`, `ownerId`, `afterDate`, `beforeDate`, `videogameIds`, `past`), so unset filters
# are left out instead of being sent as null.
TOURNAMENT_SEARCH = (
    """
query TournamentSearch($page: Int!, $perPage: Int!, $filter: TournamentPageFilter!) {
  tournaments(query: {page: $page, perPage: $perPage, sortBy: "startAt asc", filter: $filter}) {
    pageInfo { total totalPages }
    nodes { ...TournamentFields }
  }
}
"""
    + TOURNAMENT_FIELDS
)
TOURNAMENT_SEARCH_PATH = "tournaments"

TOURNAMENT_BY_SLUG = (
    """
query TournamentBySlug($slug: String!) {
  tournament(slug: $slug) {
    ...TournamentFields
    events { ...EventFields }
  }
}
"""
    + TOURNAMENT_FIELDS
    + EVENT_FIELDS
)

LEAGUE_EVENTS = (
    """
query LeagueEvents($slug: String!, $page: Int!, $perPage: Int!) {
  league(slug: $slug) {
    id
    events(query: {page: $page, perPage: $perPage}) {
      pageInfo { total totalPages }
      nodes {
        ...EventFields
        tournament { ...TournamentFields }
      }
    }
  }
}
"""
    + TOURNAMENT_FIELDS
    + EVENT_FIELDS
)
LEAGUE_EVENTS_PATH = "league.events"

EVENT_STANDINGS = (
    """
query EventStandings($eventId: ID!, $page: Int!, $perPage: Int!) {
  event(id: $eventId) {
    id
    standings(query: {page: $page, perPage: $perPage}) {
      pageInfo { total totalPages }
      nodes {
        placement
        entrant { ...EntrantFields }
      }
    }
  }
}
"""
    + ENTRANT_FIELDS
)
EVENT_STANDINGS_PATH = "event.standings"

# Slot order is kept as-is: slot 0 becomes player A, slot 1 player B.
# A game score of -1 marks a DQ (as does displayScore "DQ").
EVENT_SETS = """
query EventSets($eventId: ID!, $page: Int!, $perPage: Int!) {
  event(id: $eventId) {
    id
    sets(page: $page, perPage: $perPage) {
      pageInfo { total totalPages }
      nodes {
        id
        state
        completedAt
        fullRoundText
        winnerId
        displayScore
        slots {
          entrant {
            id
            participants { player { id } }
          }
          standing { stats { score { value } } }
        }
      }
    }
  }
}
"""
EVENT_SETS_PATH = "event.sets"

# Starting page sizes (SPEC §4); `paginate` halves them on a complexity error.
STANDINGS_PER_PAGE = 100
SETS_PER_PAGE = 40
TOURNAMENTS_PER_PAGE = 50
LEAGUE_EVENTS_PER_PAGE = 50
