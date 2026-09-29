"""Publishing a finished article to the company blog: approval first, a header image,
and a saved draft that is never lost behind an error."""

from __future__ import annotations


from app.core.logger import get_logger

log = get_logger(__name__)


class WriterPublishingMixin:
    """Part of ContentWriter: blog publishing."""

    def _publish_blog_post(self, args: dict):
        """Save the post as a draft and ask a human before it goes live. The approval
        carries the real title and slug, so whoever approves knows the address. With
        `post_id`, only the approval is asked for again, for a draft already saved."""
        from app.repositories.blog_repository import BlogRepository
        title = (args.get("title") or "").strip()
        body = (args.get("body_markdown") or "").strip()
        post_id = str(args.get("post_id") or "").strip()
        image_path = (args.get("og_image_path") or "").strip() or None
        if post_id:
            post = BlogRepository().get_by_id(post_id, self.company_id)
            if not post:
                return self._err("publish_blog_post", f"no saved draft with post_id {post_id}")
            title = title or str(post.get("title") or "")
            body = body or str(post.get("body_markdown") or "")
            image_path = image_path or post.get("og_image_path")
        else:
            if not title or not body:
                return self._err("publish_blog_post", "title and body_markdown are both required")
            if len(body) < 200:
                return self._err(
                    "publish_blog_post",
                    "that body is too short to be the finished post - pass the full Markdown, "
                    "not a summary or an outline",
                )
            if not image_path and args.get("generate_image"):
                image_path = self._blog_header_image(title, args.get("excerpt") or "")
            post = BlogRepository().create_draft(self.company_id, {
                "title": title,
                "body_markdown": body,
                "excerpt": args.get("excerpt"),
                "meta_description": args.get("meta_description"),
                "keywords": args.get("keywords"),
                "slug": args.get("slug"),
                "og_image_path": image_path,
                "author": self.node.get("name"),
            })
            if not post:
                return self._err("publish_blog_post", "could not save the draft")

        approval = self._request_publish_approval(post, title, body)
        if not approval:
            # The draft exists; say so, with what is needed to finish the job.
            return (
                {"success": False, "partial_success": True, "draft_saved": True,
                 "approval_created": False, "post_id": post["id"], "slug": post["slug"],
                 "url_path": f"/blog/{post['slug']}",
                 "error": "The draft is saved, but the approval request could not be created.",
                 "instruction": "Tell the user the draft IS saved (give the post_id and the "
                                "address it will take) but it is not awaiting approval, so it "
                                "cannot go live yet. Offer to retry by calling "
                                "publish_blog_post again with this post_id."},
                {"type": "blog_draft_saved", "post_id": post["id"], "slug": post["slug"],
                 "approval_created": False, "agent": self.ROLE},
            )
        return (
            {"success": True, "status": "pending_approval", "draft_saved": True,
             "approval_created": True, "post_id": post["id"],
             "slug": post["slug"], "url_path": f"/blog/{post['slug']}",
             "approval_id": approval["id"], "has_image": bool(image_path),
             "message": f"Draft saved. It will be live at /blog/{post['slug']} once approved - "
                        "it is NOT public yet.",
             "instruction": "Say clearly that it is saved as a draft awaiting approval and is not "
                            "live. Give the URL it will take, so they know the address before "
                            "agreeing to it."},
            {"type": "approval_requested", "approval_id": approval["id"],
             "title": approval.get("title"), "risk": "medium", "agent": self.ROLE},
        )

    def _request_publish_approval(self, post: dict, title: str, body: str) -> dict | None:
        """The approval for publishing `post`, or None when it could not be created."""
        try:
            from app.services.workflow.approval_service import ApprovalService
            return ApprovalService().request_approval(
                company_id=self.company_id,
                title=f"Publish blog post: {title[:70]}",
                type="blog_publish",
                payload={
                    "post_id": post["id"],
                    "slug": post["slug"],
                    "title": title,
                    "excerpt": post.get("excerpt"),
                    "word_count": len(body.split()),
                    "written_by": self.node.get("name"),
                },
                department_id=self._dept_id,
                risk_level="medium",
                created_by=self.node.get("name"),
            ) or None
        except Exception as e:
            log.error(f"publish approval failed for post {post.get('id')}: {e}")
            return None

    def _blog_header_image(self, title: str, excerpt: str) -> str | None:
        """A header image for the post, or None. Never blocks publishing: the words are
        the post."""
        try:
            from app.services.content.asset_generation_service import AssetGenerationService
            result = AssetGenerationService().generate_image(
                self.company_id,
                prompt=f"Header image for an article titled '{title}'. {excerpt[:200]}",
                platform="blog",
                style="corporate",
                dimensions="1200x630",
                aspect_ratio="1.91:1",
                agent_role=self.ROLE,
                department_id=self._dept_id,
                tags=["blog", "og_image"],
                context="Blog header / social share image",
            )
        except Exception as e:
            log.warning(f"blog header image failed: {e}")
            return None
        if not result.get("success"):
            log.warning(f"blog header image failed: {result.get('error')}")
            return None
        return result.get("relative_path")
