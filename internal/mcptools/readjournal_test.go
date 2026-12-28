package mcptools

import "testing"

func TestWeeklyJournalReadOnly(t *testing.T) {
	hint := weeklyJournalTool().Annotations.ReadOnlyHint
	if hint == nil || !*hint {
		t.Fatal("weekly-journal must explicitly advertise read-only access")
	}
}
