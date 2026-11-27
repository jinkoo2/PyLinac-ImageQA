import os

from pylinac import LeedsTOR

from ..utils.helper import obj_serializer
from . import helper

def run_analysis(device_id, input_file, output_dir, config, notes, metadata, log_message):

    if not input_file:
        raise Exception(f"input_file not valid - {input_file}")

    if not os.path.exists(input_file):
        raise Exception(f"input_file not found - {input_file}")

    if not output_dir:
        raise Exception(f"output_dir not valid - {output_dir}")

    log_message(f'Input File: {input_file}')
    log_message(f'Output directory: {output_dir}')
    if not os.path.exists(output_dir):
        os.makedirs(output_dir)

    # Catphan analysis logic
    log_message('Running analysis...')
    phantom = LeedsTOR(input_file)
    params = config['analysis_params']
    
    phantom.analyze(**params)

    # print results
    log_message(phantom.results())

    file = os.path.join(output_dir, 'analyzed_image.png')
    log_message(f'saving image: {file}')
    phantom.save_analyzed_image(filename=file)

    helper.copy_logo(config=config, output_dir=output_dir, log_message=log_message)

    helper.publish_planar_pdf(
        phantom=phantom,
        output_dir=output_dir,
        config=config,
        notes=notes,
        metadata=metadata,
        log_message=log_message,
    )

    helper.save_result_as_txt(phantom=phantom, output_dir=output_dir, log_message=log_message)
    
    helper.save_result_as_json(phantom=phantom, output_dir=output_dir, device_id=device_id, notes=notes, config=config, metadata=metadata, log_message=log_message)
    
    helper.append_result_to_phantom_csv(phantom=phantom, output_dir=output_dir, device_id=device_id, notes=notes, metadata=metadata, log_message=log_message)


    log_message('Analysis completed.')

