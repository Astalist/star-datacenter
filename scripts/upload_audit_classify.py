"""Pure normalization of Douyin work-list review fields."""


def classify(work):
    """Return stable status code/text; unknown values remain pending."""
    work = work or {}
    status = work.get('status') if isinstance(work.get('status'), dict) else {}
    review = work.get('review') if isinstance(work.get('review'), dict) else {}
    visibility = work.get('visibility') if isinstance(work.get('visibility'), dict) else {}
    reasons = []
    if status.get('is_delete'):
        return 'deleted', '作品已删除'
    if status.get('is_prohibited'):
        return 'rejected', '作品审核不通过或已被禁止分发'
    if status.get('in_reviewing') or str(review.get('status')) in {'0', '1'}:
        return 'reviewing', '审核中'
    if visibility.get('is_limited') or visibility.get('limit'):
        return 'reduced', '限流或流量减少'
    if status.get('private_status') not in (None, 0, '0') or status.get('is_private'):
        return 'private', '私密或仅自己可见'
    if status.get('self_see') or not status.get('allow_share', True):
        return 'reduced', '仅自己可见或受限分发'
    details = ' '.join(str(item.get('text') or '') for item in (review.get('details') or [])
                       if isinstance(item, dict))
    if str(review.get('status')) == '4' or any(word in details for word in ('减少推荐', '流量减少', '限流')):
        return 'reduced', details[:255] or '减少推荐'
    if str(review.get('status')) in {'2', '3'}:
        return 'normal', '审核通过'
    if status.get('reviewed') and not status.get('in_reviewing'):
        return 'normal', '审核通过'
    # The observed work_list commonly omits review metadata for distributed works.
    if status.get('aweme_id') and not status.get('is_delete') and not status.get('self_see'):
        return 'normal', '作品可正常分发'
    for key in ('status_msg', 'review_status_desc', 'status_desc', 'reason'):
        if status.get(key) is not None and str(status[key]).strip():
            reasons.append(str(status[key]).strip())
    return 'pending', '; '.join(reasons)[:255] or '审核状态待确认'

