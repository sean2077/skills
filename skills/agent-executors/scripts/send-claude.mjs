import { readFileSync, realpathSync } from "node:fs";
import net from "node:net";
import { fileURLToPath } from "node:url";

const usage = "Usage: node send-claude.mjs [UTF8_FILE|-]\nNo argument: read MESSAGE. Target: TARGET_CC_SOCKET / TARGET_CC_TOKEN.";

export async function sendClaudeInbox({
  socket,
  token = null,
  content,
  ownSocket = null,
  platform = process.platform,
  timeoutMs = 5000,
  signalController = null,
} = {}) {
  if (!socket) {
    return {
      ok: false,
      status: "not_sent",
      message: "Missing TARGET_CC_SOCKET from the intended receiver",
    };
  }
  if (
    ownSocket &&
    (platform === "win32"
      ? ownSocket.toLowerCase() === socket.toLowerCase()
      : ownSocket === socket)
  ) {
    return {
      ok: false,
      status: "not_sent",
      message: "Target is the sender's own inbox; use the receiver's address",
    };
  }
  if (platform === "win32" && !token) {
    return {
      ok: false,
      status: "not_sent",
      message: "The native Windows inbox requires TARGET_CC_TOKEN",
    };
  }
  if (content === undefined || content === null) {
    return {
      ok: false,
      status: "not_sent",
      message: "Supply a UTF-8 file, - for stdin, or MESSAGE",
    };
  }

  const frames = [];
  if (token) frames.push({ type: "auth", token });
  frames.push({ type: "user", message: { role: "user", content: String(content) } });
  const wire = frames.map(frame => JSON.stringify(frame)).join("\n") + "\n";

  const boundedTimeout =
    typeof timeoutMs === "number" && Number.isFinite(timeoutMs) && timeoutMs > 0
      ? Math.floor(timeoutMs)
      : 5000;

  return new Promise(resolve => {
    let settled = false;
    let connected = false;
    let timedOut = false;
    let interrupted = false;

    const connection = net.createConnection({ path: socket });

    const done = result => {
      if (settled) return;
      settled = true;
      if (signalController && signalController.activeChild?.handle === connection) {
        signalController.activeChild = null;
      }
      resolve(result);
    };

    const abortConnection = () => {
      if (settled) return;
      interrupted = true;
      connection.destroy(new Error("Inbox submission interrupted"));
    };

    if (signalController) {
      signalController.activeChild = {
        handle: connection,
        kill: abortConnection,
        stop: abortConnection,
      };
      if (signalController.aborted) {
        abortConnection();
        return;
      }
    }

    connection.setTimeout(boundedTimeout, () => {
      timedOut = true;
      connection.destroy(new Error("Inbox write timed out"));
    });

    connection.on("error", () => {
      const unconfirmed = connected && (timedOut || interrupted);
      done({
        ok: false,
        status: unconfirmed ? "unconfirmed" : "not_sent",
        timedOut,
        interrupted,
        message: "Inbox submission failed; check the intended live receiver",
      });
    });

    connection.once("connect", () => {
      connected = true;
      connection.end(wire);
    });

    connection.once("finish", () => {
      done({
        ok: true,
        status: "submitted",
        message: "Submitted; receiver acceptance is not acknowledged",
      });
      connection.destroy();
    });
  });
}

function isMainModule() {
  if (!process.argv[1]) return false;
  try {
    return realpathSync(fileURLToPath(import.meta.url)) === realpathSync(process.argv[1]);
  } catch {
    return false;
  }
}

async function runCli() {
  const [source, ...extra] = process.argv.slice(2);
  if (source === "--help" && extra.length === 0) {
    console.log(usage);
    process.exit(0);
  }

  const fail = message => {
    console.error(message);
    process.exit(1);
  };

  if (extra.length) fail(usage);
  const address = process.env.TARGET_CC_SOCKET;
  const token = process.env.TARGET_CC_TOKEN;
  if (!address) fail("Missing TARGET_CC_SOCKET from the intended receiver");
  const ownAddress = process.env.CLAUDE_CODE_MESSAGING_SOCKET;
  if (
    ownAddress &&
    (process.platform === "win32"
      ? ownAddress.toLowerCase() === address.toLowerCase()
      : ownAddress === address)
  ) {
    fail("Target is the sender's own inbox; use the receiver's address");
  }
  if (process.platform === "win32" && !token) {
    fail("The native Windows inbox requires TARGET_CC_TOKEN");
  }

  let content = process.env.MESSAGE;
  if (source !== undefined) {
    let bytes;
    try {
      bytes = readFileSync(source === "-" ? 0 : source);
    } catch {
      fail("Cannot read the message input");
    }
    try {
      content = new TextDecoder("utf-8", { fatal: true, ignoreBOM: true }).decode(bytes);
    } catch {
      fail("Cannot read the message input as UTF-8");
    }
  }
  if (content === undefined) fail("Supply a UTF-8 file, - for stdin, or MESSAGE");

  const result = await sendClaudeInbox({
    socket: address,
    token,
    content,
    ownSocket: ownAddress,
    platform: process.platform,
  });
  if (result.ok) {
    console.log(result.message);
  } else {
    console.error(result.message);
    process.exitCode = 1;
  }
}

if (isMainModule()) {
  await runCli();
}
