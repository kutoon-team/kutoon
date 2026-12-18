import CoreGraphics
import Foundation
import ImageIO
import Testing
import UniformTypeIdentifiers
@testable import EngineKit

@Suite("Review contract")
struct ReviewContractTests {
    @Test func chapterStateSampleDecodes() throws {
        let state = try JSONDecoder().decode(ChapterState.self, from: Repo.sample("chapter_state"))
        #expect(state.layout.slices.count == 2)
        #expect(state.regions.regions.map(\.kind) == [.bubble, .bubble, .sfx])
        #expect(state.regions.regions[1].textBox == nil)
        #expect(state.regions.regions[0].bubbleBox == Box(x0: 100, y0: 2000, x1: 420, y1: 2210.5))
        #expect(state.regions.suppressed.count == 1)
        #expect(state.regions.regions[0].sourceText == "어, 진짜요?\n안 챙겨주셔도\n되는데…")
        #expect(state.regions.ocr?.engine == "apple-vision")
        #expect(state.regions.draft?.drafted == 1)
        #expect(state.regions.regions[0].draftText?.hasPrefix("啊，真的吗？") == true)
        #expect(state.regions.regions[0].draftIsStale == false)
        #expect(state.regions.polish?.polished == 2)
        let sfx = state.regions.regions[2]
        #expect(sfx.translation == "嗒" && sfx.sfxReading == "저벅" && sfx.sfxGuessed && sfx.displayText == "嗒")
    }

    @Test func glossarySampleDecodes() throws {
        let state = try JSONDecoder().decode(GlossaryState.self, from: Repo.sample("glossary_state"))
        #expect(state.glossary.characters.map(\.zh) == ["金美度", "李英"])
        #expect(state.glossary.characters[0].gender == .f && state.glossary.characters[1].locked)
        #expect(state.check?.minorHit == false)
        let op = GlossaryOp.delete(kind: "term", id: "t-1")
        let json = try JSONSerialization.jsonObject(with: JSONEncoder().encode(op)) as! [String: String]
        #expect(json == ["op": "delete", "kind": "term", "id": "t-1"])
    }

    @Test func jobStatusSampleDecodes() throws {
        let job = try JSONDecoder().decode(JobStatus.self, from: Repo.sample("job_status"))
        #expect(job.state == .running && job.fraction == 120.0 / 301.0)
    }

    @Test func componentAndHardwareSamplesDecode() throws {
        let models = try JSONDecoder().decode(ModelsState.self, from: Repo.sample("models_state"))
        #expect(models.models.first?.optional == true)
        let hardware = try JSONDecoder().decode(HardwareState.self, from: Repo.sample("hardware_state"))
        #expect(hardware.tier == "high" && hardware.draftModel == "hy-mt3-7b-q8" && hardware.gpu?.kind == "apple")
    }

    @Test func editOpsEncodeLikeTheEngineExpects() throws {
        let region = ReviewRegion(
            id: "m-1", kind: .sfx, origin: .manual, bubbleBox: nil, textBox: Box(x0: 1, y0: 2, x1: 30, y1: 40),
            score: nil, review: .confirmed, edited: false
        )
        let ops: [RegionOp] = [
            .create(region),
            .update(RegionUpdate(id: "a", textBox: Box(x0: 0, y0: 0, x1: 10, y1: 10), clearBubbleBox: true)),
            .delete(id: "b"),
        ]
        let json = try JSONSerialization.jsonObject(with: JSONEncoder().encode(ops)) as! [[String: Any]]
        #expect(json[0]["op"] as? String == "create")
        let created = json[0]["region"] as! [String: Any]
        #expect(created["bubbleBox"] is NSNull, "optional boxes must be sent as explicit nulls")
        #expect(created["textBox"] as? [Double] == [1, 2, 30, 40])
        #expect(json[1]["clearBubbleBox"] as? Bool == true)
        #expect(json[1]["kind"] == nil, "absent update fields must be omitted, not null")
        #expect(json[2]["id"] as? String == "b")
    }

    @Test func inverseRestoresEveryTouchedRegion() {
        let a = ReviewRegion(
            id: "a", kind: .bubble, origin: .auto, bubbleBox: Box(x0: 0, y0: 0, x1: 100, y1: 100),
            textBox: nil, score: 0.5, review: .pending, edited: false
        )
        let doc = ChapterRegions(
            schemaVersion: 1, revision: 1, layoutHash: "x", detection: nil, regions: [a], suppressed: []
        )
        let inverse = ReviewSession.inverse(of: [.update(RegionUpdate(id: "a", kind: .sfx)), .delete(id: "a")], in: doc)
        #expect(inverse == [
            .create(a),
            .update(RegionUpdate(
                id: "a", kind: .bubble, bubbleBox: a.bubbleBox, textBox: nil,
                clearBubbleBox: false, clearTextBox: true, review: .pending, sfxHint: false
            )),
        ])
    }
}

/// Edits against the real engine process (no model needed: regions are seeded on disk).
@Suite("Review session (integration)", .serialized, .enabled(if: Repo.engineInstalled, "run `uv sync` in engine/"))
@MainActor
struct ReviewSessionIntegrationTests {
    /// A 3-slice chapter with two pending auto regions already saved.
    private func makeChapter() throws -> URL {
        // <tmp>/review-<uuid>/第01话: the series folder (glossary, rules) stays private to the test.
        let dir = FileManager.default.temporaryDirectory.appending(path: "review-\(UUID().uuidString)/第01话")
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        for i in 1...3 { try writePNG(width: 400, height: 1000, to: dir.appending(path: "\(i).png")) }
        let seeded = """
        {"schemaVersion":1,"revision":1,"layoutHash":"seed","detection":null,"suppressed":[],
         "regions":[
          {"id":"low","kind":"bubble","origin":"auto","bubbleBox":[10,100,200,300],"textBox":[30,150,180,250],
           "score":0.3,"review":"pending","edited":false},
          {"id":"high","kind":"text","origin":"auto","bubbleBox":null,"textBox":[50,1500,300,1600],
           "score":0.9,"review":"pending","edited":false}]}
        """
        let data = dir.appending(path: ".comic_translate")
        try FileManager.default.createDirectory(at: data, withIntermediateDirectories: true)
        try Data(seeded.utf8).write(to: data.appending(path: "regions.json"))
        return dir
    }

    private func writePNG(width: Int, height: Int, to url: URL) throws {
        let ctx = CGContext(
            data: nil, width: width, height: height, bitsPerComponent: 8, bytesPerRow: 0,
            space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGImageAlphaInfo.noneSkipLast.rawValue
        )!
        ctx.setFillColor(gray: 1, alpha: 1)
        ctx.fill(CGRect(x: 0, y: 0, width: width, height: height))
        let dest = CGImageDestinationCreateWithURL(url as CFURL, UTType.png.identifier as CFString, 1, nil)!
        CGImageDestinationAddImage(dest, ctx.makeImage()!, nil)
        #expect(CGImageDestinationFinalize(dest))
    }

    private func withSession(_ body: (ReviewSession, URL) async throws -> Void) async throws {
        let log = EngineLog(url: FileManager.default.temporaryDirectory.appending(path: "review-\(UUID()).log"))
        let engine = EngineManager(log: log, locate: { EngineLocation(root: Repo.engine) })
        // Never touch the real user data (the SFX dictionary) from tests.
        let userData = FileManager.default.temporaryDirectory.appending(path: "comic-user-\(UUID())")
        engine.extraEnvironment = { ["COMIC_USER_DATA_DIR": userData.path(percentEncoded: false)] }
        defer { try? FileManager.default.removeItem(at: userData) }
        await engine.start()
        defer { engine.stopAndWait() }
        let client = try #require(engine.client)
        let chapter = try makeChapter()
        defer { try? FileManager.default.removeItem(at: chapter.deletingLastPathComponent()) }
        let session = ReviewSession(path: chapter.path(percentEncoded: false), client: client)
        await session.load()
        #expect(session.lastError == nil)
        try await body(session, chapter)
    }

    @Test func confirmingAnSfxFillsTheRegionAndTheDictionary() async throws {
        try await withSession { session, _ in
            #expect(session.sfxDictionary?.entries.contains { $0.ko == "하아" && $0.origin == .builtin } == true)
            let high = try #require(session.regions.first { $0.id == "high" })
            #expect(session.sfxSuggestions(for: high, query: "喘").contains { $0.ko == "하아" })

            // A second rendering for 하아 sits next to the built-in one, most recent first.
            await session.confirmSfx("high", ko: "하아", zh: "呻吟……", remember: true)
            #expect(session.sfxDictionary?.renderings(of: "하아…").map(\.zh) == ["呻吟……", "哈啊"])
            await session.confirmSfx("high", ko: "파스스", zh: "簌簌", remember: true)
            let confirmed = try #require(session.regions.first { $0.id == "high" })
            #expect(confirmed.translation == "簌簌" && confirmed.sfxReading == "파스스" && confirmed.translationEdited)
            #expect(session.sfxDictionary?.entries.first { $0.ko == "파스스" }?.origin == .user)
            #expect(session.lastError == nil)

            await session.undo()
            #expect(session.regions.first { $0.id == "high" }?.translation == "呻吟……", "each confirmation is one undo step")
        }
    }

        @Test func manualLetteringIsSavedAndUndoable() async throws {
        try await withSession { session, _ in
            let style = TypesetStyle(font: "PingFangSC-Regular", size: 44, color: "#C00000", rotation: -8, offsetY: 12)
            await session.setTypeset("low", style)
            #expect(session.regions.first { $0.id == "low" }?.typeset == style && session.lastError == nil)
            var bigger = style
            bigger.size = 50
            await session.setTypeset("low", bigger)
            await session.undo()
            #expect(session.regions.first { $0.id == "low" }?.typeset == style, "undo restores the previous style")
            await session.undo()
            #expect(session.regions.first { $0.id == "low" }?.typeset == nil, "and then automatic")
            await session.setTypeset("low", TypesetStyle())
            #expect(session.regions.first { $0.id == "low" }?.typeset == nil, "an empty style means automatic")
        }
    }

        @Test func replaceAllAndRulesAreOneUndoStepEach() async throws {
        try await withSession { session, _ in
            await session.setTranslation("low", "英儿，等等…………")
            await session.setTranslation("high", "英儿！")
            let replacer = try #require(TextReplacer(find: "英儿", replace: "小英", regex: false))
            #expect(session.matches(.translation, replacer).count == 2)
            #expect(await session.replace(.translation, replacer) == 2)
            #expect(session.regions.compactMap(\.translation).sorted() == ["小英！", "小英，等等…………"])
            await session.undo()
            #expect(session.regions.first { $0.id == "high" }?.translation == "英儿！", "replace-all undoes at once")

            await session.saveRules([ReplaceRule(find: "…{3,}", replace: "……", regex: true)])
            #expect(session.rules?.rules.count == 1 && session.lastError == nil)
            #expect(await session.applyRulesToChapter() == 1)
            #expect(session.regions.first { $0.id == "low" }?.translation == "英儿，等等……")
        }
    }

    @Test func brushTouchUpAndUndo() async throws {
        try await withSession { session, _ in
            await session.setReviewComplete(true)
            await session.cleanImages()  // nothing to erase: still writes one clean image per slice
            #expect(session.hasClean && session.lastError == nil)
            await session.patchClean(.restore, [BrushStroke(points: [CGPoint(x: 100, y: 990), CGPoint(x: 120, y: 1010)], radius: 6)])
            #expect(session.document?.clean?.patches == 1 && session.document?.clean?.undoable == 1, "\(String(describing: session.lastError))")
            await session.undoCleanPatch()
            #expect(session.document?.clean?.patches == 0 && session.document?.clean?.undoable == 0)
            await session.undoCleanPatch()
            #expect(session.lastError != nil, "nothing left to undo")
        }
    }

        @Test func workLanguagesConvertTranslationsAndSfx() async throws {
        try await withSession { session, _ in
            #expect(session.work?.saved == false && session.targetLanguage == "zh-Hans")
            await session.setLanguages(source: "ja", target: "zh-Hans", convertChapter: false)
            #expect(session.lastError != nil && session.work?.settings.sourceLanguage == "ko", "Japanese not supported yet")

            await session.setTranslation("low", "软件里的信息")
            await session.setLanguages(source: "ko", target: "zh-TW", convertChapter: false)
            #expect(session.work?.saved == true && session.targetLanguage == "zh-TW")
            await session.convertTranslations(to: "zh-TW")
            let low = try #require(session.regions.first { $0.id == "low" })
            #expect(low.translation == "軟體裡的資訊" && low.translationEdited, "converted, flags kept")

            await session.confirmSfx("high", ko: "하아", zh: "哈啊", remember: false)
            #expect(session.regions.first { $0.id == "high" }?.translation == "哈啊")
            await session.confirmSfx("high", ko: "쪽", zh: "亲吻声", remember: false)
            #expect(session.regions.first { $0.id == "high" }?.translation == "親吻聲", "dictionary text shown in the target script")
        }
    }

        /// What is saved in the translation box is exactly what the page shows (punctuation included),
    /// for a bubble and for an SFX.
    @Test func savedTranslationIsWhatThePageShows() async throws {
        try await withSession { session, chapter in
            await session.setReviewComplete(true)
            await session.cleanImages()
            await session.setKind("high", .sfx)
            let typed = ["low": "等等...你说什么！！", "high": "哈啊...1"]
            for (id, text) in typed { await session.setTranslation(id, text) }
            #expect(session.lastError == nil)

            let layout = try #require(session.layout)
            let doc = try #require(session.document)
            let folder = try #require(doc.clean?.folder)
            var drawn: [String: String] = [:]
            for slice in layout.slices {
                let clean = try #require(CGImage.load(ChapterExporter.cleanURL(root: chapter, folder: folder, slice: slice)))
                let original = CGImage.load(chapter.appending(path: slice.file))
                _ = SliceRenderer().render(
                    slice: slice, layout: layout, regions: doc.regions, clean: clean, original: original,
                    lettering: { id, l in drawn[id] = l.text.replacingOccurrences(of: "\n", with: "") })
            }
            #expect(drawn == typed)
        }
    }

        @Test func regexReplacerUsesDollarGroups() throws {
        let r = try #require(TextReplacer(find: "(.)度小姐", replace: "$1度", regex: true))
        #expect(r.apply("美度小姐好") == "美度好")
        #expect(TextReplacer(find: "(", replace: "", regex: true) == nil, "invalid pattern")
    }

        @Test func finishAndReopenChapterReview() async throws {
        try await withSession { session, _ in
            #expect(session.layout?.height == 3000)
            #expect(session.stale, "seeded layoutHash does not match the files")
            #expect(session.regions.map(\.id) == ["low", "high"], "reading order")
            #expect(session.numbers == ["low": 1, "high": 2])
            #expect(!session.isReviewComplete)

            await session.setReviewComplete(true)
            #expect(session.isReviewComplete)
            #expect(session.regions.allSatisfy { $0.review == .confirmed }, "finishing approves every region")

            await session.setReviewComplete(false)
            #expect(!session.isReviewComplete && session.lastError == nil)
        }
    }

    @Test func editKindDeleteCreateRoundTrip() async throws {
        try await withSession { session, _ in
            await session.setKind("high", .sfx)
            #expect(session.regions.first { $0.id == "high" }?.kind == .sfx)

            let moved = Box(x0: 10, y0: 2000, x1: 200, y1: 2200)
            await session.setBoxes("low", bubble: moved)
            let low = try #require(session.regions.first { $0.id == "low" })
            #expect(low.bubbleBox == moved && low.edited)
            #expect(session.regions.map(\.id) == ["high", "low"], "kept in reading order")

            await session.delete("low")
            #expect(session.regions.map(\.id) == ["high"] && session.document?.suppressed.count == 1)
            await session.undo()
            #expect(session.regions.contains { $0.id == "low" } && session.document?.suppressed.isEmpty == true)

            let id = try #require(await session.create(kind: .bubble, box: Box(x0: 50, y0: 2500, x1: 300, y1: 2700)))
            let created = try #require(session.regions.first { $0.id == id })
            #expect(created.origin == .manual && created.review == .confirmed && session.selection == id)
            await session.undo()
            #expect(!session.regions.contains { $0.id == id } && session.selection == nil)
        }
    }

    @Test func movingBubbleAndTextTogetherIsOneUndoStep() async throws {
        try await withSession { session, _ in
            let before = try #require(session.regions.first { $0.id == "low" })
            let bubble = Box(x0: 20, y0: 112, x1: 210, y1: 312)
            let text = Box(x0: 40, y0: 162, x1: 190, y1: 262)
            await session.setBoxes("low", bubble: bubble, text: text, name: "移动区域")
            let moved = try #require(session.regions.first { $0.id == "low" })
            #expect(moved.bubbleBox == bubble && moved.textBox == text)
            #expect(session.undoName == "移动区域")

            await session.undo()
            let restored = try #require(session.regions.first { $0.id == "low" })
            #expect(restored.bubbleBox == before.bubbleBox && restored.textBox == before.textBox)
            #expect(!session.canUndo)
        }
    }

    @Test func sourceTextAndSfxSuggestions() async throws {
        try await withSession { session, _ in
            // Seeded file predates the OCR fields: they decode with defaults.
            #expect(session.regions.allSatisfy { $0.sourceText == nil && !$0.sfxHint && !$0.textEdited })

            await session.setSourceText("low", "고친 원문")
            let low = try #require(session.regions.first { $0.id == "low" })
            #expect(low.sourceText == "고친 원문" && low.textEdited && session.undoName == "修改原文")

            await session.acceptSfx(["low", "high"])
            #expect(session.regions.allSatisfy { $0.kind == .sfx })
            #expect(session.undoName == "2 个改为拟声词")
            await session.undo()
            #expect(session.regions.first { $0.id == "high" }?.kind == .text, "one undo restores the whole batch")
            #expect(session.regions.first { $0.id == "low" }?.kind == .bubble)

            await session.setDraftText("high", "我改的初译")
            let high = try #require(session.regions.first { $0.id == "high" })
            #expect(high.draftText == "我改的初译" && high.draftEdited && session.undoName == "修改初译")

            await session.setTranslation("high", "最终译文")
            #expect(session.regions.first { $0.id == "high" }?.translationEdited == true)
            await session.undo()
            #expect(session.regions.first { $0.id == "high" }?.translation == nil, "undo clears the new translation")

            await session.dismissSfx("high")
            #expect(session.regions.first { $0.id == "high" }?.sfxHint == false && session.lastError == nil)
        }
    }

    @Test func glossaryEditsRoundTripThroughTheEngine() async throws {
        try await withSession { session, chapter in
            await session.loadGlossary()
            let state = try #require(session.glossary)
            #expect(state.glossary.characters.isEmpty)
            func norm(_ url: URL) -> String {
                url.resolvingSymlinksInPath().path(percentEncoded: false).trimmingCharacters(in: CharacterSet(charactersIn: "/"))
            }
            #expect(norm(URL(filePath: state.seriesRoot)) == norm(chapter.deletingLastPathComponent()), "series = parent folder")

            let mido = GlossaryCharacter(
                id: "c-1", ko: "김미도", zh: "金美度", gender: .f, role: "女主角", aliases: [],
                firstChapter: state.chapterKey, locked: false
            )
            await session.editGlossary([.upsertCharacter(mido)])
            #expect(session.glossary?.glossary.characters.first?.locked == true, "human edits lock the entry")
            await session.editGlossary([.delete(kind: "character", id: "c-1")])
            #expect(session.glossary?.glossary.characters.isEmpty == true && session.lastError == nil)

            // Two edits sent back to back (a name, then the gender picker) used to lose the second
            // to a stale revision; it is now retried on the fresh glossary.
            var taeju = GlossaryCharacter(
                id: "c-2", ko: "태주", zh: "泰柱", gender: .m, role: "", aliases: [],
                firstChapter: state.chapterKey, locked: false
            )
            var dayul = taeju
            dayul.id = "c-3"
            dayul.ko = "다율"
            dayul.zh = "多率"
            dayul.gender = .f
            async let first: Void = session.editGlossary([.upsertCharacter(taeju)])
            async let second: Void = session.editGlossary([.upsertCharacter(dayul)])
            _ = await (first, second)
            taeju.zh = "泰周"
            await session.editGlossary([.upsertCharacter(taeju)])
            let names = Set(session.glossary?.glossary.characters.map(\.zh) ?? [])
            #expect(names == ["泰周", "多率"] && session.lastError == nil)
        }
    }

    @Test func invalidEditIsReportedAndChangesNothing() async throws {
        try await withSession { session, _ in
            let before = session.document
            await session.setBoxes("low", bubble: Box(x0: 5, y0: 5, x1: 6, y1: 6))
            #expect(session.lastError != nil && session.document == before && !session.canUndo)
        }
    }

    @Test func staleRevisionReloadsInsteadOfOverwriting() async throws {
        try await withSession { session, chapter in
            // Someone else (another window, a detection run) writes revision 2 behind our back.
            let file = chapter.appending(path: ".comic_translate/regions.json")
            var json = try JSONSerialization.jsonObject(with: Data(contentsOf: file)) as! [String: Any]
            json["revision"] = 5
            try JSONSerialization.data(withJSONObject: json).write(to: file)

            await session.setKind("low", .sfx)
            #expect(session.lastError?.isConflict == true)
            #expect(session.document?.revision == 5, "reloaded the newer document")
            #expect(session.regions.first { $0.id == "low" }?.kind == .bubble, "our edit was not applied blindly")
        }
    }
}
