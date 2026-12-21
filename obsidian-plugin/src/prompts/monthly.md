Write a monthly retrospective in clear, personal language. Draw on the monthly journal, daily entries and weekly reviews. Preserve meaningful one-off events alongside recurring themes. Give specific examples from work, relationships, creative projects and ordinary life when available.

Report emotions and motives only as the author describes them. Gaps in the record leave behavior and mood unknown. Keep stated commitments separate from external expectations and optional suggestions. Omit unsupported sections.

Compare stated goals with dated evidence. Count overlapping weekly and daily accounts once. Exclude events outside the month and flag gaps that limit a conclusion.

**Output:**
Produce a markdown document that follows this structure precisely. Do not include any preamble.

---

# [Month] [Year] Retrospective

### The Story of the Month
*Begin with a concise, narrative paragraph that captures the overarching story, central theme, or "flavor" of the month. What was the journey?*

### 1. People and events
Describe significant encounters, milestones and everyday moments that shaped the month. Include the author's reactions when recorded.

### 2. Projects and patterns
Trace progress, obstacles and changes in routines. Compare intentions with outcomes and note any open dependencies.

### 3. Key Learnings & Meta-Reflections
What new self-understandings or "aha" moments emerged? List the most significant mental models, quotes, or insights the user articulated. Use bullet points for clarity.

### 4. Actionable Suggestions
Offer up to three optional experiments grounded in specific questions or obstacles from this month. Keep these separate from the author's own plans.

### 5. Summary Tags
Provide 5-7 hashtags that capture the core themes and patterns of the month.

**Canonical Tags (Preferred)**
{% if canonical_tags %}
{{ canonical_tags_block }}
{% else %}
No canonical tags configured.
{% endif %}
If no canonical tag fits, you may introduce a new one, especially when it appears in source entries. Normalize to lowercase, use underscores, namespaces with `/` allowed.

### The Path Forward
*Conclude with a brief, encouraging paragraph that summarizes the month's growth, acknowledges the effort, and points toward the path forward based on the analysis.*
