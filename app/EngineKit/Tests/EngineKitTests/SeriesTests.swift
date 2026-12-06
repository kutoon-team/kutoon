import Foundation
import Testing
@testable import EngineKit

@Suite struct SeriesTests {
    private func sample() throws -> SeriesState {
        try JSONDecoder().decode(SeriesState.self, from: Repo.sample("series_state"))
    }

    @Test func seriesSampleDecodes() throws {
        let state = try sample()
        #expect(state.title == "作品" && state.chapters.count == 2)
        #expect(state.chapters[0].stage == .exported && state.chapters[0].pendingSfx == 3)
        #expect(state.chapters[1].stage == .new && state.chapters[1].title == "第02话")
    }

    @Test func detectPhaseOnlyTouchesUndetectedChapters() throws {
        let state = try sample()
        #expect(BatchPlan.steps(for: state.chapters[0], phase: .detect, export: true).isEmpty)
        #expect(BatchPlan.steps(for: state.chapters[1], phase: .detect, export: true) == [.detect])
    }

    @Test func translatePhaseNeedsReviewAndSkipsDoneSteps() throws {
        var chapter = try sample().chapters[1]
        chapter.detected = true
        #expect(BatchPlan.steps(for: chapter, phase: .translate, export: true).isEmpty)
        #expect(BatchPlan.skipReason(for: chapter, phase: .translate, export: true) == "未审查")

        chapter.reviewed = true
        #expect(BatchPlan.steps(for: chapter, phase: .translate, export: false) == [.ocr, .glossary, .draft, .polish, .clean])
        chapter.ocr = true
        chapter.glossary = true
        chapter.draft = true
        #expect(BatchPlan.steps(for: chapter, phase: .translate, export: true) == [.polish, .clean, .export])

        chapter.minorHit = true
        #expect(BatchPlan.steps(for: chapter, phase: .translate, export: true).isEmpty)
        #expect(BatchPlan.skipReason(for: chapter, phase: .translate, export: true) == "未通过未成年人检查")
    }

    @Test func finishedChapterIsExportedOnlyOnce() throws {
        let done = try sample().chapters[0]
        #expect(BatchPlan.steps(for: done, phase: .translate, export: true).isEmpty)
        var notExported = done
        notExported.exportedAt = nil
        #expect(BatchPlan.steps(for: notExported, phase: .translate, export: true) == [.export])
    }
}

@Suite struct ExportNamingTests {
    struct Fixture: Decodable {
        struct Case: Decodable { let title: String; let target: String; let expected: String }
        let cases: [Case]
    }

    @Test func namesFollowTheSharedCases() throws {
        let url = Repo.root.appending(path: "shared/fixtures/export_names.json")
        let fixture = try JSONDecoder().decode(Fixture.self, from: Data(contentsOf: url))
        for c in fixture.cases {
            #expect(ExportNaming.name(c.title, target: c.target) == c.expected, "\(c.title) → \(c.target)")
        }
    }
}
