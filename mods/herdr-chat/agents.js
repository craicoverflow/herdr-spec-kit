// The agents a chat can be with, and what is said of each. Pure: the window and the bridge share it.
// To add one: its entry here, and its adapter in bridge/session.js's ADAPTERS.
//   name     what the window calls it
//   program  what a message about its process calls it
//   resume   the command that goes on with a conversation in a terminal

export const AGENTS = {
  claude: { name: "Claude", program: "Claude Code", resume: (id) => ["claude", "--resume", id] },
  agy: { name: "agy", program: "agy", resume: (id) => ["agy", "--conversation", id] },
};

/** The agent of a conversation. Its meta names none until it is connected, or when an older bridge made it. */
export const agentOf = (meta) => AGENTS[meta?.provider] ?? AGENTS.claude;
