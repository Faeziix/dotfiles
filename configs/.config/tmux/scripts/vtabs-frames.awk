function sgr_colour(layer, hex) {
  return sprintf("\033[%d;2;%d;%d;%dm", layer, strtonum("0x" substr(hex, 2, 2)), strtonum("0x" substr(hex, 4, 2)), strtonum("0x" substr(hex, 6, 2)))
}

function ansi_from_tmux_style(text,    out, start, end, parts, count, i) {
  out = ""
  while ((start = index(text, "#[")) > 0) {
    out = out substr(text, 1, start - 1)
    text = substr(text, start + 2)
    end = index(text, "]")
    count = split(substr(text, 1, end - 1), parts, /[, ]+/)
    for (i = 1; i <= count; i++)
      if (parts[i] ~ /^fg=#[0-9a-fA-F]+$/) out = out sgr_colour(38, substr(parts[i], 4))
    text = substr(text, end + 1)
  }
  return out text
}

function fitted_name(row, width,    room) {
  room = width - 6 - length(icon[program[row]]) - suffix_width[row]
  if (name_width[row] <= room) return name[row]
  return substr(name[row], 1, int((room - 1) * length(name[row]) / name_width[row])) "…"
}

function tab_row(row, selected, width,    text, blank) {
  blank = sprintf("%" width "s", "")
  text = selected ? sgr_colour(48, surface) sgr_colour(38, accent) : sgr_colour(38, tab)
  text = text blank "\r" (selected ? "▌\033[1m" : " ") sprintf("%2d ", number[row])
  if (selected) text = text sgr_colour(38, bright)
  text = text icon[program[row]] " " fitted_name(row, width) "\033[22m"
  return text sprintf("\033[%dG", width - suffix_width[row]) suffix[row] "\033[0m"
}

function hidden_row(row, hidden, arrow) {
  return sgr_colour(38, muted) "\033[3m" sprintf(" %2d %s %d more", number[row], arrow, hidden) "\033[0m\033[K"
}

function cut(text, room) {
  return (length(text) <= room) ? text : substr(text, 1, room - 1) "…"
}

function base_name(path) {
  sub(/\/+$/, "", path)
  sub(/^.*\//, "", path)
  return path
}

function at(line) {
  return "\033[" line ";1H\033[K"
}

function window_start(total, room, chosen,    first) {
  if (total <= room) return 1
  first = chosen - int(room / 2)
  if (first > total - room + 1) first = total - room + 1
  return (first < 1) ? 1 : first
}

function session_line(own, line, width) {
  return at(line - 1) at(line) sgr_colour(38, green) "  " sgr_colour(38, bright) "\033[1m" cut(session_name[own], width - 4) "\033[0m"
}

function needs_rows(own,    i, count) {
  for (i = 1; i <= needs; i++) if (need_window[i] != window[own]) count++
  return count + 0
}

function needs_section(own, height, width, shown, total,    i, line, out, glyph, place, title, room, drawn_rows, tally, heading, hint) {
  line = height - shown
  for (i = 1; i <= needs; i++) if (need_window[i] != window[own]) tally[need_state[i]]++
  heading = tally["waiting"] ? tally["waiting"] " waiting" : ""
  if (tally["done"]) heading = heading (heading == "" ? "" : " · ") tally["done"] " done"
  if (length(heading) > width - 3) heading = tally["waiting"] + tally["done"] ""
  hint = (width - length(heading) >= 10) ? "Alt+a" : ""
  out = at(line - 1) "\033[" line ";1H" sgr_colour(48, tally["waiting"] ? red : green) sgr_colour(38, dark) "\033[1m"
  out = out sprintf(" %s%*s ", heading, width - 2 - length(heading), hint) "\033[0m"
  for (i = 1; i <= needs && drawn_rows < shown; i++) {
    if (need_window[i] == window[own]) continue
    drawn_rows++
    line++
    glyph = (need_state[i] == "waiting") ? sgr_colour(38, red) "" : sgr_colour(38, green) ""
    title = cut(need_title[i], width - 4)
    place = (need_session[i] == session_name[own] || need_title[i] == need_session[i]) ? "" : need_session[i]
    room = width - 5 - length(title)
    out = out at(line) " " glyph " " sgr_colour(38, bright) title
    if (place != "" && room >= 5) out = out " " sgr_colour(38, muted) "\033[3m" cut(place, room) "\033[23m"
    targets = targets (line - 1) " " need_pane[i] "\n"
  }
  return out "\033[0m"
}

function frame_for(session, own, height, width,    total, first, last, room, line, row, i, out, waiting, shown, bottom, above) {
  total = size[session]
  targets = ""
  if (height >= 12) {
    waiting = needs_rows(own)
    shown = (waiting > int(height / 4)) ? int(height / 4) : waiting
  }
  bottom = height - (shown ? shown + 2 : 0)
  room = bottom - (height >= 12 ? 2 : 0)
  first = window_start(total, room, position[own])
  last = (total > room) ? first + room - 1 : total
  out = "\033[?25l\033[?7l\033[0m"
  above = room - (last - first + 1)
  for (line = 1; line <= above; line++) out = out at(line)
  for (i = first; i <= last; i++) {
    row = member[session, i]
    out = out "\033[" line++ ";1H"
    if (i == first && first > 1 && row != own) out = out hidden_row(row, first, "↑")
    else if (i == last && last < total && row != own) out = out hidden_row(row, total - last + 1, "↓")
    else out = out tab_row(row, row == own, width)
  }
  if (height >= 12) out = out session_line(own, bottom, width)
  if (shown) out = out needs_section(own, height, width, shown, waiting)
  return out
}

BEGIN {
  FS = "\t"
  split(theme, t, " ")
  bright = t[1]; muted = t[2]; accent = t[3]; surface = t[4]; green = t[5]; red = t[6]; dark = t[7]; tab = t[8]
}

FILENAME == ARGV[1] { icon[$1] = $2; next }

$1 == "needs" {
  key = sprintf("%d %015d %06d", $2 != "waiting", $3, ++unsorted)
  need_line[key] = $0
  next
}

{
  row = ++rows
  session = $1
  window[row] = $2
  number[row] = $3
  alerts[row] = $4
  split($5, strip, " ")
  strip_pane[row] = strip[1]
  strip_height[row] = strip[2]
  strip_width[row] = strip[3]
  program[row] = $6
  name[row] = $7
  name_width[row] = $8
  suffix[row] = ansi_from_tmux_style($9)
  suffix_width[row] = $10
  session_name[row] = base_name($11)
  session_of[row] = session
  position[row] = ++size[session]
  member[session, position[row]] = row
}

END {
  RS = "^$"
  count = asorti(need_line, order)
  for (i = 1; i <= count; i++) {
    split(need_line[order[i]], f, "\t")
    needs++
    need_state[i] = f[2]; need_pane[i] = f[4]; need_window[i] = f[5]
    need_session[i] = base_name(f[6])
    need_title[i] = (f[7] == "" || f[7] == "Claude Code") ? need_session[i] : f[7]
  }
  for (row = 1; row <= rows; row++) {
    if (strip_pane[row] == "" || strip_pane[row] in drawn) continue
    drawn[strip_pane[row]] = 1
    frame = frame_for(session_of[row], row, strip_height[row], strip_width[row])
    side = state_dir "/" strip_pane[row]
    printf "%s", targets > (side ".targets")
    close(side ".targets")
    path = state_dir "/" strip_pane[row] ".frame"
    previous = ""
    if ((getline previous < path) > 0 && previous == frame) { close(path); continue }
    close(path)
    printf "%s", frame > path
    close(path)
    printf "%s\t%s\t%s\n", strip_pane[row], window[row], alerts[row]
  }
}
