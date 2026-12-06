import Foundation
import Testing
@testable import EngineKit

@Suite("Wire contract")
struct ContractTests {
    @Test("health sample shared with the Python tests decodes and re-encodes losslessly")
    func healthSample() throws {
        let data = try Repo.sample("health")
        let health = try JSONDecoder().decode(HealthResponse.self, from: data)
        #expect(health.status == .ready)
        #expect(health.apiVersion == EngineContract.apiVersion)
        #expect(health.models.map(\.state) == [.ready, .unloaded])
        #expect(health.memory.rssBytes == 8_589_934_592)

        let reencoded = try JSONSerialization.jsonObject(with: JSONEncoder().encode(health)) as? NSDictionary
        let original = try JSONSerialization.jsonObject(with: data) as? NSDictionary
        #expect(reencoded == original)
    }

    @Test func errorSample() throws {
        let error = try JSONDecoder().decode(ErrorResponse.self, from: Repo.sample("error"))
        #expect(error.error.code == "unauthorized")
        #expect(error.error.retryable == false)
    }

    @Test func handshakeParses() {
        let line = #"COMIC_ENGINE_HANDSHAKE {"event":"listening","port":53817,"pid":4242,"apiVersion":1}"#
        #expect(EngineHandshake.parse(line) == EngineHandshake(event: "listening", port: 53817, pid: 4242, apiVersion: 1))
    }

    @Test(arguments: [
        "INFO engine listening",
        #"COMIC_ENGINE_HANDSHAKE {"event":"listening","port":0,"pid":1,"apiVersion":1}"#,
        #"COMIC_ENGINE_HANDSHAKE {"event":"other","port":80,"pid":1,"apiVersion":1}"#,
        "COMIC_ENGINE_HANDSHAKE not-json",
        #"  COMIC_ENGINE_HANDSHAKE {"event":"listening","port":80,"pid":1,"apiVersion":1}"#,
    ])
    func handshakeRejects(line: String) {
        #expect(EngineHandshake.parse(line) == nil)
    }

    @Test func tokenIsRandomAndURLSafe() {
        let a = EngineManager.makeToken()
        let b = EngineManager.makeToken()
        #expect(a != b)
        #expect(a.count == 43)  // 32 bytes, base64url without padding
        #expect(a.allSatisfy { $0.isLetter || $0.isNumber || $0 == "-" || $0 == "_" })
    }
}
