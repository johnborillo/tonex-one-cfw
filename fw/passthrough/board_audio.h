/* User-confirmed ToneX One audio profile, 2026-11-30.
 * Four TDM slots are not four independent headphone outputs. Keeping DAC1R and
 * DAC2R muted is part of the electrically/listening-tested board configuration.
 */
#ifndef TONEX_BOARD_AUDIO_H
#define TONEX_BOARD_AUDIO_H

#define AUDIO_FIRMWARE_ID "clean-start-1"
#define AUDIO_RAIL_PAD 42       /* AD_B0_00 / GPIO1.0, HIGH enables +/- analog rails */
#define AUDIO_CODEC_PDN_PAD 94  /* B1_04, LOW resets codec */
#define AUDIO_OUTPUT_MUTE_CP 0  /* AD_B0_03, HIGH mutes analog output */
#define AUDIO_DEFAULT_SHIFT 2  /* -12 dB sample gain */

static const uint8_t board_codec[0x15] = {
  0x37,0xfd,0x1c,0x00,0x22,0x22,0x30,0x30,0x30,0x30,0x22,0x00,0x00,0x00,
  0x18,0xff,0x18,0xff,0x04,0x05,0x0a
};
#endif
