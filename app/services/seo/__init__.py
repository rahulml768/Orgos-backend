"""Everything about how OUR OWN site is doing in search.

Grouped because it is one pipeline read end to end: crawl the site, score what came back,
rank-check it against real SERPs, measure the pages, then render the two reports a founder
actually opens. Eight files that only ever call each other, and the largest of them is three
and a half thousand lines on its own.
"""
