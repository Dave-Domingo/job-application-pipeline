# pipeline/exceptions.py


class MissingRequiredDraftError(Exception):
    """Raised when a pipeline node requires a draft that is absent.

    Silent None propagation was the failure mode behind prior bugs (missing
    close sentence, missing retrieval manifest, empty letter sections). Any
    get_latest_draft() call that returns None for a required type must raise
    this instead of continuing.
    """
    def __init__(self, draft_type: str, application_id: str):
        self.draft_type = draft_type
        self.application_id = application_id
        super().__init__(
            f"Required draft '{draft_type}' not found for application {application_id}."
        )
