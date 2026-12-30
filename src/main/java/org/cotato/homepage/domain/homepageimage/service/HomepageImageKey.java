package org.cotato.homepage.domain.homepageimage.service;

import java.util.Arrays;
import java.util.List;
import java.util.UUID;
import java.util.regex.Matcher;
import java.util.regex.Pattern;
import java.util.stream.Collectors;

import org.cotato.homepage.domain.homepageimage.model.HomepageImageException;
import org.cotato.homepage.domain.homepageimage.model.HomepageImageSlot;

/**
 * 원본 키에 크기별 파일의 폭을 함께 적는다. DB 열을 늘리지 않고, 프론트는 공개 주소만으로 파일을 고른다.
 * 예: 원본 {uuid}-w384-640.webp, 크기별 파일 {uuid}-384.webp와 {uuid}-640.webp
 */
public record HomepageImageKey(String base, List<Integer> widths, String extension) {
	public static final int MAX_WIDTHS = 8;
	private static final int MAX_WIDTH = 3840;
	private static final Pattern NAME = Pattern.compile(
		"([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})(?:-w([0-9]{1,4}(?:-[0-9]{1,4})*))?"
			+ "\\.(jpg|png|webp)");

	public HomepageImageKey {
		widths = widths == null ? List.of() : List.copyOf(widths);
		int previous = 0;
		for (int width : widths) {
			if (width <= previous || width > MAX_WIDTH) {
				throw HomepageImageException.invalid("사진 크기 정보가 올바르지 않습니다.");
			}
			previous = width;
		}
		if (widths.size() > MAX_WIDTHS) {
			throw HomepageImageException.invalid("사진 크기 정보가 올바르지 않습니다.");
		}
	}

	public static HomepageImageKey create(HomepageImageSlot slot, String extension, List<Integer> widths) {
		return new HomepageImageKey(slot.prefix() + "/" + UUID.randomUUID(), widths, extension);
	}

	/** 다른 영역의 키나 임의 경로는 거절한다. */
	public static HomepageImageKey parse(HomepageImageSlot slot, String objectKey) {
		String folder = slot.prefix() + "/";
		if (objectKey != null && objectKey.startsWith(folder)) {
			Matcher matcher = NAME.matcher(objectKey.substring(folder.length()));
			if (matcher.matches()) {
				List<Integer> widths = matcher.group(2) == null ? List.of()
					: Arrays.stream(matcher.group(2).split("-")).map(Integer::valueOf).toList();
				HomepageImageKey key = new HomepageImageKey(folder + matcher.group(1), widths, matcher.group(3));
				// 0384처럼 같은 폭의 다른 표기는 실제 파일 이름과 어긋난다.
				if (key.original().equals(objectKey)) {
					return key;
				}
			}
		}
		throw HomepageImageException.invalid("사진 영역 또는 저장 정보가 올바르지 않습니다.");
	}

	public String original() {
		String suffix = widths.isEmpty() ? ""
			: widths.stream().map(String::valueOf).collect(Collectors.joining("-", "-w", ""));
		return base + suffix + "." + extension;
	}

	public String sized(int width) {
		return base + "-" + width + "." + extension;
	}
}
