"Adapter for the obsolete replay hook in the shared entry guard.\n\nword57.agent57.intake intentionally discards its legacy replay decision before\nthe revision-aware remember node. Never expose archived questions to that hook.\nBoth systems use this same protocol adapter. No model, prompt or graph changes."


class CurrentHistory:
    def original_questions(self, sid):
        from journal64 import check_sid

        check_sid(sid)
        return ()
