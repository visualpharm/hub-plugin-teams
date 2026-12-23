# Decisions

## 2026-12-23 The owner's reply is checked against what was on screen
By: hub-dev (technical, within the owner's request). The owner's `send` carries `seen`,
the lines on screen; they do not refuse the reply, any other newer line is shown first. Automatic
replies and clients without the field keep the strict check. Alternatives: send in any
case (the owner may miss a changed question), ask for a confirmation (the owner's press
of Send needs no second one). On screen: not below the lowest line that has been
visible; lines above it count even when several came at once.
