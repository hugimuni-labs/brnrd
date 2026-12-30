#!/bin/bash
# Run on a plugged-in Mac. Exercise the real child process and assertion.
set -eu
cd "$(dirname "$0")"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
cat > "$tmp/main.swift" <<'SWIFT'
import Foundation
let awake = Awake()
func hasAssertion() throws -> Bool {
    let check = Process()
    let output = Pipe()
    check.executableURL = URL(fileURLWithPath: "/usr/bin/pmset")
    check.arguments = ["-g", "assertions"]
    check.standardOutput = output
    try check.run()
    let data = output.fileHandleForReading.readDataToEndOfFile()
    check.waitUntilExit()
    precondition(check.terminationStatus == 0)
    let lines = String(decoding: data, as: UTF8.self).components(separatedBy: "\n")
    for (header, detail) in zip(lines, lines.dropFirst()) {
        if header.contains("caffeinate") && header.contains("PreventSystemSleep")
            && detail.split(separator: " ").last.map(String.init) == String(ProcessInfo.processInfo.processIdentifier) {
            return true
        }
    }
    return false
}
func expect(_ expected: Bool) throws {
    for _ in 0..<25 {
        if try hasAssertion() == expected { return }
        Thread.sleep(forTimeInterval: 0.1)
    }
    fatalError("Expected assertion: \\(expected)")
}
try expect(false)
try awake.setEnabled(true)
try awake.setEnabled(true)
try expect(true)
try awake.setEnabled(false)
try expect(false)
print("Power assertion enabled and released")
SWIFT
xcrun swiftc Awake.swift "$tmp/main.swift" -o "$tmp/test"
"$tmp/test"
