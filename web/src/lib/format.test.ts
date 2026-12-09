import { formatBytes, formatClock, formatDuration, formatTimestamp } from "./format";

describe("format helpers", () => {
  it("formats byte sizes", () => {
    expect(formatBytes(0)).toBe("0 B");
    expect(formatBytes(1536)).toBe("1.5 KB");
    expect(formatBytes(5 * 1024 * 1024)).toBe("5.0 MB");
  });

  it("formats durations and clocks", () => {
    expect(formatDuration(45)).toBe("45 s");
    expect(formatDuration(125)).toBe("2 min 05 s");
    expect(formatDuration(3725)).toBe("1 h 02 min");
    expect(formatClock(65)).toBe("1:05");
    expect(formatClock(3665)).toBe("1:01:05");
  });

  it("formats segment timestamps with milliseconds", () => {
    expect(formatTimestamp(1.234)).toBe("00:01.234");
    expect(formatTimestamp(61.5)).toBe("01:01.500");
  });
});
