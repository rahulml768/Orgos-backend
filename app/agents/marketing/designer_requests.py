"""Asking the designer for a picture and attaching it to the posts it was made for.

THIS BELONGS TO WHAT IS BEING MADE, NOT TO A JOB TITLE. It lived on the social media
manager, so a post written by the content writer - which is where a founder's "tell
people what we do" actually lands - could not have a picture at all. Both writers
produce things that get posted; both can ask.
"""

from __future__ import annotations

from app.agents.marketing.social_copy import SocialCopyMixin

from app.core.logger import get_logger

log = get_logger(__name__)


class DesignerRequestMixin:
    """Part of ContentBaseAgent: image requests to the Creative Designer."""

    @staticmethod
    def _norm_platform(name) -> str:
        return SocialCopyMixin.canonical_social_platform(name)

    def _card_led(self) -> bool:
        """Whether the founder's request makes this picture a card of words (see coded_card).
        Asked here too: the writer may order the picture before it writes the post."""
        ask = getattr(self, "_founder_card_led", None)
        try:
            return bool(ask()) if callable(ask) else False
        except Exception:
            return False

    def _remaining_image_count(self) -> int:
        from app.agents.brief_checks import wholly_text_only
        from app.agents.marketing.director import requested_image_count, requested_post_count
        from app.agents.marketing.social_preview import platforms_named_in

        task = getattr(self, "_task", "") or ""
        if wholly_text_only(task):
            return 0
        total = max(1, requested_post_count(task), len(platforms_named_in(task)),
                    len(getattr(self, "_posts_this_turn", None) or []))
        allowed = requested_image_count(task, total)
        return max(0, allowed - getattr(self, "_images_requested_this_turn", 0))

    def _request_image(self, args: dict):
        """Ask the creative designer for one image, with nothing summarised in between.

        The designer is reached as an agent, not as a plan: same company, same brand, its
        own creative director and QA loop intact. What changes is who asks - the person
        who wrote the post, holding the exact words, rather than a decomposition three
        restatements away from them.
        """
        headline = (args.get("headline") or "").strip()
        if not headline:
            return self._err("request_image", "give me the exact words for the image")
        # AS MANY PICTURES AS THE FOUNDER ASKED FOR, NOT ONE PER POST. The director counts
        # "3 posts, 1 with an image" when it briefs the team - but asked straight to the
        # social manager there is no director, and this made a second image for a post
        # the founder wanted text-only. Same count, read the same way, on this path too.
        made = getattr(self, "_images_requested_this_turn", 0)
        if self._remaining_image_count() == 0:
            return self._err(
                "request_image",
                "No more images are requested in this set. Respect the founder's "
                "text-only or image-count brief. Instagram copy without media remains "
                "a draft and cannot be published as a feed post.")
        # A PICTURE BELONGS TO A POST. Asked for one tweet, the writer also ordered a LinkedIn
        # picture - two minutes of drawing for a post that was never written.
        written = [p for p in (getattr(self, "_posts_this_turn", None) or [])
                   if isinstance(p, dict) and str(p.get("copy") or "").strip()]
        want = self._norm_platform(args.get("platform") or "linkedin")
        if written and want not in ("", "general", "social") and not any(
                self._norm_platform(p.get("platform")) == want for p in written):
            feeds = sorted({str(p.get("platform") or "") for p in written} - {""})
            return self._err(
                "request_image",
                f"No {want} post was written this turn, so a picture for it would belong to "
                f"nothing. Pictures go with the posts that exist: {', '.join(feeds)}.")
        try:
            from app.agents.registry import agent_for
            from app.repositories.agent_repository import AgentRepository
            row = next((a for a in (AgentRepository().get_all_by_company(self.company_id) or [])
                        if (a.get("role") or "").strip().lower() == "creative_designer"), None)
        except Exception as e:
            log.warning(f"request_image: could not read the roster: {e}")
            row = None
        if not row:
            # NAMED, NOT SILENT. A post that quietly comes back without its picture is
            # the failure this whole path exists to remove.
            return self._err(
                "request_image",
                "This company has no creative designer on the roster, so there is nobody "
                "to make the image. Say that plainly - do not return the post as though "
                "the picture were coming.")

        designer = agent_for(self.company_id, row)
        # SEEN, NOT JUST DONE. The designer runs inside this call rather than as its own
        # delegation, so the team panel showed the writer "generating image" and never the
        # designer doing it - the founder asked where Jordan was. An activity line alone was
        # not enough: the team cards and the orchestration list are built from node events,
        # so Jordan still had no card. The same start/done pair a hand-off emits, under the
        # writer who asked.
        import time as _time
        import uuid as _uuid
        design_node = str(_uuid.uuid4())
        design_started = _time.time()
        designer_name = row.get("name") or "Designer"
        try:
            agents = getattr(self, "_agents", None)
            dept = (agents.get_department(row.get("department_id")) if agents else None) or {}
            self._emit_orch(event="node_start", id=design_node,
                            parent_id=getattr(self, "_orch_node_id", None),
                            agent=designer_name, role="creative designer",
                            department=dept.get("name"),
                            task=f"Image for {self.node.get('name') or 'the writer'}'s "
                                 f"{args.get('platform') or 'social'} post"[:160],
                            status="active")
            self._emit_orch(event="activity",
                            message=f"{designer_name} (creative designer): "
                                    f"designing the image for "
                                    f"{self.node.get('name') or 'the writer'}'s post")
        except Exception:
            pass
        designer._task = self._task or f"image for a {args.get('platform') or 'social'} post"
        # Same job, so anything the designer records lands where the rest of the team reads
        # it - this is a handoff like any other, just one specialist to another.
        designer._job = getattr(self, "_job", None)
        platform = (args.get("platform") or "linkedin").strip()
        post_copy = (args.get("post_copy") or "").strip()
        if not post_copy:
            post_copy = next((str(p.get("copy") or "").strip()
                              for p in (getattr(self, "_posts_this_turn", None) or [])
                              if isinstance(p, dict) and not p.get("asset_id")
                              and self._norm_platform(p.get("platform")) ==
                              self._norm_platform(platform)), "")
        brief = {
            "headline": headline,
            "content": post_copy[:1500] or headline,
            "subline": (args.get("subline") or "").strip(),
            "platform": platform,
            "footer": (self._company_website() or "").replace("https://", "").rstrip("/"),
            "request": (args.get("request") or "").strip(),
            "style_from": (args.get("style_from") or "").strip(),
            # News, or the company introducing itself, is a card: an invented product screen is
            # where garbled words and stock faces come from.
            "news": bool(getattr(self, "_announcing", False)) or self._card_led(),
        }
        # TWICE, BECAUSE THE DESIGNER REFUSES ONCE ON PURPOSE. Its copy judge bounces a
        # headline it reads as generic and hands back the brand's own sentences to write
        # from - then renders on the next call whatever comes back. Called once from here,
        # that deliberate first refusal looked like a failure and the post lost its image.
        result = None
        try:
            for _ in (1, 2):
                out = designer._design_creative(brief)
                result = out[0] if isinstance(out, tuple) and out else out
                if isinstance(result, dict) and result.get("success"):
                    break
        except Exception as exc:
            log.warning(f"request_image: designer failed: {exc}")
            result = {"error": "The designer could not finish the image"}
        try:
            self._emit_orch(event="node_done", id=design_node,
                            duration_ms=int((_time.time() - design_started) * 1000))
        except Exception:
            pass
        if not isinstance(result, dict) or not result.get("success") or result.get("qa_pass") is not True:
            failure = result if isinstance(result, dict) else {}
            why = str(failure.get("error") or failure.get("why")
                      or failure.get("qa_issues")
                      or "the image did not pass design QA")[:200]
            # Kept for the end of the turn: the writer's summary said "no image is needed"
            # about a post whose picture had just been drawn and rejected.
            if not hasattr(self, "_picture_rejections"):
                self._picture_rejections = []
            self._picture_rejections.append(why)
            # THE IMAGE FAILED, NOT THE POST. Told only why, the writer treated a missing
            # picture as a missing post: asked for three posts, one with an image, it
            # returned two text-only posts and called that the campaign. A rejected image
            # stays unattached - a bad picture must never ride out on a post - but the
            # post it was for is still owed.
            return self._err(
                "request_image",
                f"{why}. The post this image was for is still part of what was asked: keep "
                "it in the set, mark it as waiting for its image, and say in one line that "
                "the image did not pass review and can be redone.")

        asset_id = result.get("asset_id")
        if not asset_id:
            return self._err("request_image", "the designer returned no image asset id")
        self._images_requested_this_turn = made + 1
        self._record_asset_from_designer(asset_id, platform)
        # The id, in the job file, as a fact. Whoever schedules or reuses this picture
        # later - another specialist this turn, or a follow-up message - needs the real id
        # rather than the knowledge that some image exists.
        job = getattr(self, "_job", None)
        if job is not None and asset_id:
            job.deliver(
                f"{row.get('name') or 'Creative designer'} (creative designer), "
                f"for {self.node.get('name') or 'the writer'}",
                f"image for the {brief['platform']} post: {headline}",
                [f"image asset {asset_id}"],
            )
        return (
            {"success": True, "asset_id": asset_id,
             "art_direction": result.get("art_direction"),
             "url": f"/api/v1/assets/{asset_id}/file",
             "instruction": (
                 "The image exists and is stored. Attach this asset_id to the post it was "
                 "made for - it belongs to that post and to no other. Say what the image "
                 "shows; do not claim it was published. The id is for the attach step "
                 "only: never write it, or the image URL, into the post copy or your "
                 "reply - the picture is shown with the post.")},
            {"type": "asset_generated", "asset_id": asset_id, "agent": self.ROLE})

    def _record_asset_from_designer(self, asset_id, platform: str) -> None:
        """Carry the asset into this run's own generated list, so the reply can show it."""
        if not asset_id:
            return
        # Created on first use, the way the base recorder does it. Appending to an
        # attribute that only the designer ever initialises raised AttributeError here,
        # which the except below swallowed - so the image existed and the reply could
        # not show it.
        if not hasattr(self, "_generated_assets"):
            self._generated_assets = []
        try:
            self._generated_assets.append({
                "asset_id": asset_id,
                "platform": (platform or "").strip().lower(),
                "prompt": "image for a social post",
                "url": f"/api/v1/assets/{asset_id}/file",
            })
        except Exception as e:
            log.debug(f"request_image: could not record the asset locally: {e}")
            return
        self._attach_to_written_posts(asset_id, platform)

    def _attach_to_written_posts(self, asset_id: str, platform: str) -> None:
        """Give this image to a post already written this turn that has none.

        _store_drafts pairs posts with the images made SO FAR, which is only half the
        problem: the model may write the post first and ask for the picture second, and
        in the live run it did - the post was written fifty seconds before the image was
        requested, so the pairing ran against an empty list.

        Same rule from the other end: this platform's post first, then any post still
        without a picture. Never a post that already has one - two images for one post is
        how a founder ends up publishing the wrong picture.
        """
        want = self._norm_platform(platform)

        def claim(rows: list) -> dict | None:
            for p in rows or []:
                if not isinstance(p, dict) or p.get("asset_id"):
                    continue
                if want not in ("", "general", "social") and \
                        self._norm_platform(p.get("platform")) != want:
                    continue
                p["asset_id"] = asset_id
                return p
            return None

        posts = getattr(self, "_posts_this_turn", None)
        preview = getattr(self, "_preview_this_turn", None)
        if not posts and not preview:
            return
        # Both, because posts_for_founder copies into fresh dicts - patching only the
        # post would leave the card the founder actually sees without its picture.
        attached_post = claim(posts)
        claim(preview)
        if attached_post:
            row_id = (getattr(self, "_draft_row_ids", None) or {}).get(id(attached_post))
            if row_id:
                try:
                    from app.db.client import supabase
                    supabase.table("marketing_calendar_items").update(
                        {"metadata": {"asset_id": asset_id}}).eq(
                        "company_id", self.company_id).eq("id", row_id).execute()
                except Exception as e:
                    log.warning(f"could not attach image to saved draft {row_id}: {e}")
            log.info(f"attached {asset_id[:8]} to a post written earlier this turn")
